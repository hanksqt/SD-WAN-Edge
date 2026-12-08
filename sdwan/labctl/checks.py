"""`sdwan lab check <group>`: base checks against the running lab.

Each check returns `Result`s. The lab is injected, so every check runs in tests
against a FakeLab; the parsers below are pure.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..agent.ike import LIST_SAS, parse_list_sas, tunnel_up
from ..intent import MARK_MASK, MGMT_IF, RULE_PREF_CLASS, RULE_PREF_LO, RULE_PREF_LOCAL, tos
from .lab import DATA_ZONE, DC_SRV_PAGE, SERVER_ZONE, VOICE_ZONE, Lab

PING_COUNT = 10  # 2 s at 0.2 s per probe


@dataclass(frozen=True)
class Result:
    name: str
    ok: bool
    detail: str = ""


# ---- Parsers -------------------------------------------------------------------------
def ping_avg_ms(out: str) -> float | None:
    """The average from ping's `rtt min/avg/max/mdev = a/b/c/d ms` line."""
    m = re.search(r"= [\d.]+/([\d.]+)/[\d.]+/[\d.]+ ms", out)
    return float(m.group(1)) if m else None


def route_dev(out: str) -> str | None:
    """The device `ip route get` picked."""
    m = re.search(r"\bdev (\S+)", out)
    return m.group(1) if m else None


def _ms(text: str) -> float:
    m = re.fullmatch(r"([\d.]+)(us|ms|s)", text)
    if not m:
        raise ValueError(f"not a tc time: {text}")
    return float(m.group(1)) * {"us": 0.001, "ms": 1.0, "s": 1000.0}[m.group(2)]


def netem(out: str) -> tuple[float, float, float] | None:
    """(delay_ms, jitter_ms, loss_pct) from `tc qdisc show dev X`, None without netem."""
    line = next((ln for ln in out.splitlines() if "qdisc netem" in ln), None)
    if line is None:
        return None
    m = re.search(r"\bdelay (\S+)(?:\s+(\d[\d.]*(?:us|ms|s)))?", line)
    loss = re.search(r"\bloss (?:random )?([\d.]+)%", line)
    delay = _ms(m.group(1)) if m else 0.0
    jitter = _ms(m.group(2)) if m and m.group(2) else 0.0
    return delay, jitter, float(loss.group(1)) if loss else 0.0


def xfrm_policies(out: str) -> list[dict]:
    """`ip xfrm policy` as [{"sel": "0.0.0.0/0 0.0.0.0/0", "dir": "out", "mark": 11 or None}].
    `dir` is None for charon's per-socket bypass policies (`socket in`/`socket out`)."""
    pols = []
    for block in re.split(r"^(?=src )", out, flags=re.MULTILINE):
        sel = re.match(r"src (\S+) dst (\S+)", block)
        if not sel:
            continue
        d = re.search(r"^\s+dir (\w+)", block, re.MULTILINE)
        m = re.search(r"^\s+mark (0x[0-9a-f]+)/0xffffffff", block, re.MULTILINE)
        pols.append(
            {"sel": f"{sel[1]} {sel[2]}", "dir": d[1] if d else None, "mark": int(m[1], 16) if m else None}
        )
    return pols


def counter_cmd(name: str) -> str:
    """Read one of the edge's named nftables counters (table inet sdwan, nftables.nft.j2)."""
    return f"nft list counter inet sdwan {name}"


def nft_counter_packets(out: str) -> int | None:
    m = re.search(r"\bpackets (\d+)", out)
    return int(m.group(1)) if m else None


# What strongSwan prints for each proposal keyword we use, in the order it prints them.
STRONGSWAN_ALG = {
    "aes256gcm16": "AES_GCM_16-256",
    "aes128gcm16": "AES_GCM_16-128",
    "prfsha384": "PRF_HMAC_SHA2_384",
    "prfsha256": "PRF_HMAC_SHA2_256",
    "ecp384": "ECP_384",
    "ecp256": "ECP_256",
}


def ike_alg_line(proposals: str) -> str:
    """aes256gcm16-prfsha384-ecp384 -> AES_GCM_16-256/PRF_HMAC_SHA2_384/ECP_384."""
    return "/".join(STRONGSWAN_ALG.get(k, k.upper()) for k in proposals.split("-"))


def ip_rules(out: str) -> dict[int, frozenset]:
    """`ip rule` as {pref: {(key, value), ...}}, `from all` dropped: token order varies."""
    rules = {}
    for line in out.splitlines():
        m = re.match(r"(\d+):\s+(.*)", line.strip())
        if m:
            toks = m.group(2).split()
            pairs = {(toks[i], toks[i + 1]) for i in range(0, len(toks) - 1, 2)}
            rules[int(m.group(1))] = frozenset(pairs - {("from", "all")})
    return rules


def _kbit(text: str) -> int:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(bit|Kbit|Mbit|Gbit)", text)
    if not m:
        raise ValueError(f"not a tc rate: {text}")
    return round(float(m.group(1)) * {"bit": 0.001, "Kbit": 1, "Mbit": 1000, "Gbit": 1000000}[m.group(2)])


def tc_classes(out: str) -> dict[str, dict]:
    """`tc -s class show dev X` HTB classes as {"1:10": {"rate": kbit, "ceil": kbit, "pkts": n}}."""
    classes = {}
    for block in re.split(r"\n(?=class )", out):
        m = re.match(r"class htb (\S+) .*?\brate (\S+) ceil (\S+)", block)
        if m:
            sent = re.search(r"Sent \d+ bytes (\d+) pkt", block)
            classes[m.group(1)] = {
                "rate": _kbit(m.group(2)),
                "ceil": _kbit(m.group(3)),
                "pkts": int(sent.group(1)) if sent else 0,
            }
    return classes


def rtt_bounds(base_ms: float) -> tuple[float, float]:
    """What a baseline RTT may measure as: 25% under, and 25% or 8 ms over, whichever is more."""
    return base_ms * 0.75, max(base_ms * 1.25, base_ms + 8)


def _summary(bad: list[str], good: list[str]) -> str:
    return "; ".join(bad) if bad else ", ".join(good)


# ---- Underlay (phase 5) -----------------------------------------------------------------
def underlay(lab: Lab) -> list[Result]:
    it = lab.intent
    T = it.data["transports"]
    res = []

    not_ready = [n for n in lab.nodes if not lab.ready(n)]
    res.append(
        Result(
            "every node is ready", not not_ready, "not ready: " + ", ".join(not_ready) if not_ready else ""
        )
    )

    # Routers (edges, ISPs) have no default route at all; hosts only via their LAN gateway.
    routers = set(lab.edges) | set(lab.isps)
    bad = []
    for n in lab.nodes:
        rc, out, err = lab.exec(n, "ip route show default")
        routes = out.strip()
        if rc != 0:
            bad.append(f"{n}: {err.strip() or 'exec failed'}")
        elif routes and (n in routers or f"dev {MGMT_IF}" in routes):
            bad.append(f"{n}: {routes}")
    res.append(
        Result(f"no default route on edges and ISPs, none via {MGMT_IF} anywhere", not bad, "; ".join(bad))
    )

    for t in it.transports:
        target = it.wan_ip(it.hub, t)
        low, high = rtt_bounds(4 * T[t]["baseline"]["delay_ms"])  # two ISP ports, both ways
        bad, good = [], []
        for b in it.branches:
            rc, out, _ = lab.exec(b, f"ping -c {PING_COUNT} -i 0.2 -W 1 {target}", timeout=20)
            avg = ping_avg_ms(out)
            if rc != 0 or avg is None:
                bad.append(f"{b}: no reply")
            elif not low <= avg <= high:
                bad.append(f"{b}: {avg:.1f} ms")
            else:
                good.append(f"{b} {avg:.1f} ms")
        res.append(
            Result(
                f"branches reach the hub's {t} address {target}, RTT {low:g} to {high:g} ms",
                not bad,
                _summary(bad, good),
            )
        )

    bad = []
    for b in it.branches:
        for t in it.transports:
            want = it.site(b)["wan"][t]["interface"]
            got = route_dev(lab.exec(b, f"ip route get {it.wan_ip(it.hub, t)}")[1])
            if got != want:
                bad.append(f"{b} {t}: dev {got}, want {want}")
    res.append(
        Result(
            "transports don't mix: each hub WAN address routes out of its own WAN", not bad, "; ".join(bad)
        )
    )

    bad = []
    for b in it.branches:
        for zone in (DATA_ZONE, VOICE_ZONE):
            gw = it.lan_ip(b, zone)
            if lab.exec(lab.host_of(b), f"ping -c 2 -W 1 {gw}")[0] != 0:
                bad.append(f"{lab.host_of(b)} -> {gw}")
    res.append(Result("hosts reach their data and voice gateways", not bad, "; ".join(bad)))

    dc = it.host(it.hub, SERVER_ZONE)
    bad = []
    for b in it.branches:
        want = lab.host_vlan_if(b, VOICE_ZONE)
        got = route_dev(lab.exec(lab.host_of(b), f"ip route get {dc} from {it.host(b, VOICE_ZONE)}")[1])
        if got != want:
            bad.append(f"{lab.host_of(b)}: dev {got}, want {want}")
    res.append(
        Result("traffic from the phone's address leaves on the voice VLAN (W29)", not bad, "; ".join(bad))
    )

    bad, ports = [], 0
    for t in it.transports:
        base = T[t]["baseline"]
        node = T[t]["isp"]["node"]
        for port in T[t]["isp"]["ports"].values():
            for dev in (port, f"ifb-{port}"):
                ports += 1
                got = netem(lab.exec(node, f"tc qdisc show dev {dev}")[1])
                want = (float(base["delay_ms"]), float(base["jitter_ms"]), 0.0)
                if got != want:
                    bad.append(f"{node} {dev}: {got}, want {want}")
    res.append(
        Result(f"netem baseline on every ISP port, both directions ({ports} qdiscs)", not bad, "; ".join(bad))
    )

    # Fail closed: whatever the overlay state, overlay addresses never cross a WAN in clear text.
    clear = f"net {it.data['overlay']['fail_closed']}"
    bad = []
    for b in it.branches:
        for t in it.transports:
            node, port = T[t]["isp"]["node"], T[t]["isp"]["ports"][b]
            n = lab.capture(node, port, clear, 3, while_=(lab.host_of(b), f"ping -c 3 -W 1 {dc}"))
            if n:
                bad.append(f"{node} {port}: {n} clear-text packets")
    res.append(
        Result(
            "host traffic to dc-srv never crosses a WAN in clear text (fail closed)", not bad, "; ".join(bad)
        )
    )
    return res


# ---- IKE (phase 6) ---------------------------------------------------------------------
def ike(lab: Lab) -> list[Result]:
    it = lab.intent
    want_alg = ike_alg_line(it.data["ike"]["proposals"])
    res, texts = [], {}
    for site in lab.edges:
        rc, out, err = lab.exec(site, " ".join(LIST_SAS))
        texts[site] = out if rc == 0 else ""
        sas = parse_list_sas(texts[site])
        conns = [t.ike for t in it.tunnels(site)]
        down = [c for c in conns if not tunnel_up(sas, c)]
        detail = (
            (err.strip() or "swanctl failed") if rc != 0 else ("down: " + ", ".join(down) if down else "")
        )
        res.append(
            Result(f"{site}: {', '.join(conns)} ESTABLISHED and INSTALLED", rc == 0 and not down, detail)
        )

    bad = []
    for site, text in texts.items():
        sas = len(re.findall(r"^\S+: #\d+, ", text, re.MULTILINE))
        good = len(re.findall(rf"^  {re.escape(want_alg)}$", text, re.MULTILINE))
        if sas == 0 or good != sas:
            bad.append(f"{site}: {good} of {sas} IKE_SAs")
    res.append(Result(f"every IKE_SA uses {want_alg}", not bad, "; ".join(bad)))

    bad = []
    for site in lab.edges:
        pols = [p for p in xfrm_policies(lab.exec(site, "ip xfrm policy")[1]) if p["dir"]]
        marks = {p["mark"] for p in pols}
        want = {t.key for t in it.tunnels(site)}
        if marks != want:
            bad.append(f"{site}: marks {sorted(m for m in marks if m is not None)}, want {sorted(want)}")
        if any(p["mark"] is None and p["sel"] == "0.0.0.0/0 0.0.0.0/0" for p in pols):
            bad.append(f"{site}: unmarked 0.0.0.0/0 policy")
    res.append(
        Result(
            "XFRM policies carry exactly the VTI keys as marks, none unmarked (W10)", not bad, "; ".join(bad)
        )
    )
    return res


# ---- Overlay (phase 6) -------------------------------------------------------------------
def overlay(lab: Lab) -> list[Result]:
    it = lab.intent
    T = it.data["transports"]
    dc = it.host(it.hub, SERVER_ZONE)
    res = []

    bad = []
    for b in it.branches:
        for t in it.tunnels(b):
            if lab.exec(b, f"ping -c 2 -W 1 {t.remote}")[0] != 0:
                bad.append(f"{b} -> {t.remote} ({t.dev})")
    res.append(Result("every branch pings the hub end of both its tunnels", not bad, "; ".join(bad)))

    bad = []
    for b in it.branches:
        host = lab.host_of(b)
        targets = [dc] + [it.host(o, DATA_ZONE) for o in it.branches if o != b]
        bad += [f"{host} -> {d}" for d in targets if lab.exec(host, f"ping -c 2 -W 1 {d}")[0] != 0]
    res.append(Result("hosts reach dc-srv and each other through the hub", not bad, "; ".join(bad)))

    bad = []
    for b in it.branches:
        rc, out, _ = lab.exec(lab.host_of(b), f"curl -s -m 3 http://{dc}/")
        if rc != 0 or DC_SRV_PAGE not in out:
            bad.append(f"{lab.host_of(b)}: rc {rc}")
    res.append(Result(f"hosts fetch http://{dc}/ from dc-srv", not bad, "; ".join(bad)))

    # S04: each transport carries only its own encapsulation.
    bad, seen = [], []
    for b in it.branches:
        for t in it.tunnels(b):
            node, port = T[t.transport]["isp"]["node"], T[t.transport]["isp"]["ports"][b]
            want, other = (
                ("udp port 4500", "ip proto 50") if t.encap == "udp" else ("ip proto 50", "udp port 4500")
            )
            ping = (b, f"ping -c 4 -i 0.3 -W 1 {t.remote}")
            n_want = lab.capture(node, port, want, 2, while_=ping)
            n_other = lab.capture(node, port, other, 2, while_=ping)
            seen.append(f"{node} {port} {want}: {n_want}")
            if n_want == 0 or n_other != 0:
                bad.append(f"{node} {port}: {want} {n_want}, {other} {n_other}")
    res.append(
        Result(
            "mpls carries plain ESP and inet ESP in UDP 4500, never the other (S04)",
            not bad,
            _summary(bad, seen),
        )
    )

    bad = []
    for site in lab.edges:
        n = nft_counter_packets(lab.exec(site, counter_cmd("leak"))[1])
        if n != 0:
            bad.append(f"{site}: {n}")
    res.append(Result("the LAN-to-WAN leak counter is 0 on every edge", not bad, "; ".join(bad)))
    return res


# ---- Classes and QoS (phase 7) ---------------------------------------------------------
def lan_probe(lab: Lab, site: str) -> tuple[str, str]:
    """(LAN interface, host address) of the site's first LAN: what `ip route get ... iif` needs.
    Without iif, `ip route get` simulates the edge's own traffic, which rule 950 (W27)
    sends to the default class table whatever the mark."""
    lan = lab.intent.site(site)["lans"][0]
    return lan["name"], lab.intent.host(site, lan["zone"])


def expected_rules(lab: Lab, site: str) -> dict[int, frozenset]:
    it = lab.intent
    A = it.data["app_classes"]
    o = it.data["overlay"]
    rules = {
        RULE_PREF_LOCAL: frozenset({("to", it.site(site)["summary"]), ("lookup", "main")}),
        RULE_PREF_LO: frozenset(
            {("iif", "lo"), ("to", o["fail_closed"]), ("lookup", str(A[it.classes[-1]]["table"]))}
        ),
    }
    for i, c in enumerate(it.classes):
        rules[RULE_PREF_CLASS + i] = frozenset(
            {("fwmark", f"{A[c]['mark']:#x}/{MARK_MASK:#x}"), ("lookup", str(A[c]["table"]))}
        )
    return rules


def classes(lab: Lab) -> list[Result]:
    it = lab.intent
    A, Q, T = it.data["app_classes"], it.data["qos"], it.data["transports"]
    dc = it.host(it.hub, SERVER_ZONE)
    res = []

    bad, n = [], 0
    for site in lab.edges:
        iif, src = lan_probe(lab, site)
        devs = {(t.peer, t.transport): t.dev for t in it.tunnels(site)}
        for peer in it.peers_of(site):
            dst = dc if not it.is_hub(site) else it.host(peer, DATA_ZONE)
            for c in it.classes:
                want = devs[(peer, A[c]["prefer"][0])]
                out = lab.exec(site, f"ip route get {dst} from {src} iif {iif} mark {A[c]['mark']:#x}")[1]
                n += 1
                if route_dev(out) != want:
                    bad.append(f"{site} {c} to {dst}: dev {route_dev(out)}, want {want}")
    res.append(Result(f"each class routes to its preferred transport ({n} lookups)", not bad, "; ".join(bad)))

    bad = []
    for site in lab.edges:
        got = ip_rules(lab.exec(site, "ip rule")[1])
        want_rules = expected_rules(lab, site)
        for pref, want in want_rules.items():
            if got.get(pref) != want:
                bad.append(f"{site} pref {pref}: {sorted(got.get(pref, ()))}")
        kernel = ({("lookup", "main")}, {("lookup", "default")})  # 32766 and 32767
        extra = sorted(
            p for p in got if p >= RULE_PREF_LOCAL and p not in want_rules and got[p] not in kernel
        )
        if extra:
            bad.append(f"{site} unexpected prefs {extra}")
    res.append(
        Result(
            "policy rules 900, 950 and one per class mark are installed as rendered", not bad, "; ".join(bad)
        )
    )

    bad = []
    for site in lab.edges:
        for t in it.transports:
            wan = it.site(site)["wan"][t]
            kbit = wan["shape_mbps"] * 1000
            got = tc_classes(lab.exec(site, f"tc -s class show dev {wan['interface']}")[1])
            want = {"1:1": (kbit, kbit)}
            want |= {
                f"1:{q['classid']}": (kbit * q["rate_pct"] // 100, kbit * q["ceil_pct"] // 100)
                for q in Q.values()
            }
            have = {k: (v["rate"], v["ceil"]) for k, v in got.items()}
            if have != want:
                bad.append(f"{site} {wan['interface']}: {have}")
    res.append(
        Result("HTB classes on every WAN have the rendered rates and ceilings", not bad, "; ".join(bad))
    )

    voice = next(c for c in it.classes if A[c]["match"].get("zones"))
    voice_q = f"1:{Q[voice]['classid']}"
    ef = f"ip[1] & 0xfc == {tos(A[voice]['dscp']):#04x}"
    bad, seen = [], []
    for b in it.branches:
        t = A[voice]["prefer"][0]
        node, port = T[t]["isp"]["node"], T[t]["isp"]["ports"][b]
        wan_if = it.site(b)["wan"][t]["interface"]
        before = tc_classes(lab.exec(b, f"tc -s class show dev {wan_if}")[1]).get(voice_q, {}).get("pkts", 0)
        ping = (lab.host_of(b), f"ping -c 5 -i 0.2 -Q 0 -I {it.host(b, VOICE_ZONE)} {dc}")
        n = lab.capture(node, port, f"{encap_filter(T[t]['encap'])} and {ef}", 3, while_=ping)
        after = tc_classes(lab.exec(b, f"tc -s class show dev {wan_if}")[1]).get(voice_q, {}).get("pkts", 0)
        seen.append(f"{b}: {n} on {node} {port}, {voice_q} +{after - before}")
        if n < 3 or after - before < 3:
            bad.append(seen[-1])
    res.append(
        Result(
            f"voice leaves with outer DSCP {A[voice]['dscp']} and lands in {voice_q} (S05)",
            not bad,
            _summary(bad, seen),
        )
    )

    default = it.classes[-1]
    bad, seen = [], []
    for b in it.branches:
        t = A[default]["prefer"][0]
        node, port = T[t]["isp"]["node"], T[t]["isp"]["ports"][b]
        ping = (lab.host_of(b), f"ping -c 5 -i 0.2 -Q 0xb8 -I {it.host(b, DATA_ZONE)} {dc}")
        enc = encap_filter(T[t]["encap"])
        n_cs0 = lab.capture(
            node, port, f"{enc} and ip[1] & 0xfc == {tos(A[default]['dscp']):#04x}", 3, while_=ping
        )
        n_ef = lab.capture(node, port, f"{enc} and {ef}", 3, while_=ping)
        seen.append(f"{b}: {n_cs0} re-marked on {node} {port}")
        if n_cs0 < 3 or n_ef:
            bad.append(f"{b}: {n_cs0} re-marked, {n_ef} still EF")
    res.append(
        Result(
            "a host claiming EF on the data VLAN is re-marked and sent as default (trust boundary)",
            not bad,
            _summary(bad, seen),
        )
    )
    return res


def encap_filter(encap: str) -> str:
    """tcpdump filter for a transport's ESP packets on the wire."""
    return "udp port 4500" if encap == "udp" else "ip proto 50"


CHECKS = {"underlay": underlay, "ike": ike, "overlay": overlay, "classes": classes}
