"""Simplified E-model (a common approximation of ITU-T G.107 for G.711).
Not the full G.107 computation: good enough to compare before/after."""


def mos(one_way_latency_ms: float, jitter_ms: float, loss_pct: float) -> float:
    effective = one_way_latency_ms + 2 * jitter_ms + 10.0
    r = 93.2 - effective / 40 if effective < 160 else 93.2 - (effective - 120) / 10
    r -= 2.5 * loss_pct
    r = max(0.0, min(100.0, r))
    return round(1 + 0.035 * r + 0.000007 * r * (r - 60) * (100 - r), 2)
