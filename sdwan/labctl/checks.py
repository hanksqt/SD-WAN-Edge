"""`sdwan lab check <group>`: base checks against the running lab.

Each check returns `Result`s. The lab is injected, so every check runs in tests
against a FakeLab; the parsers below are pure.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..intent import MGMT_IF
from .lab import DATA_ZONE, SERVER_ZONE, VOICE_ZONE, Lab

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


CHECKS = {"underlay": underlay}
