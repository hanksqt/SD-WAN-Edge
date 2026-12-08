"""`sdwan lab check <group>`: base checks against the running lab.

Each check returns `Result`s. The lab is injected, so every check runs in tests
against a FakeLab; the parsers below are pure.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..agent.ike import LIST_SAS, parse_list_sas, tunnel_up
from ..intent import MGMT_IF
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
        n = nft_counter_packets(lab.exec(site, "nft list counter inet sdwan leak")[1])
        if n != 0:
            bad.append(f"{site}: {n}")
    res.append(Result("the LAN-to-WAN leak counter is 0 on every edge", not bad, "; ".join(bad)))
    return res


CHECKS = {"underlay": underlay, "ike": ike, "overlay": overlay}
