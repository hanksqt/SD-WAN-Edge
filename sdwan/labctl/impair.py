"""Impairment profiles, relative to each transport's baseline (PROJECT_SPEC.md phase 8).

A profile turns (baseline delay, baseline jitter) into the netem arguments impair.sh
takes. The ISP node and port come from the intent (transports.<t>.isp).
"""

from __future__ import annotations

from collections.abc import Callable

from ..intent import Intent

IMPAIR_SH = "bash /lab/impair.sh"

# (delay_ms, jitter_ms) -> (delay_ms, jitter_ms, loss_pct)
PROFILES: dict[str, Callable[[int, int], tuple[int, int, int]]] = {
    "baseline": lambda d, j: (d, j, 0),
    "blackout": lambda d, j: (d, j, 100),
    "brownout": lambda d, j: (d + 40, 10, 10),
    "lossy": lambda d, j: (d, j, 10),
    "slow": lambda d, j: (d + 150, j, 0),
}


def impair_cmd(it: Intent, site: str, transport: str, profile: str) -> tuple[str, str]:
    """(ISP node, command) that applies `profile` to the ISP port facing `site` on `transport`.
    Raises ValueError for an unknown site, transport or profile."""
    if transport not in it.transports:
        raise ValueError(f"unknown transport {transport} (known: {', '.join(it.transports)})")
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile} (known: {', '.join(PROFILES)})")
    isp = it.data["transports"][transport]["isp"]
    if site not in isp["ports"]:
        raise ValueError(f"unknown site {site} (known: {', '.join(isp['ports'])})")
    base = it.data["transports"][transport]["baseline"]
    delay, jitter, loss = PROFILES[profile](base["delay_ms"], base["jitter_ms"])
    return isp["node"], f"{IMPAIR_SH} {isp['ports'][site]} {delay} {jitter} {loss}"
