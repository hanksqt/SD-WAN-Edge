"""Per-class path selection with hysteresis.

Rules, in order:
  1. A path that is down is never used.
  2. A path is compliant if it is up and meets every SLA threshold the class sets.
  3. Keep the current path while it is up and compliant (stickiness), except:
     preempt back to a MORE preferred path once that path has been compliant
     for `preempt_hold_s` seconds without a break.
  4. Leave the current path immediately if it is down, or after it has been
     non-compliant for `violation_evals` consecutive evaluations.
  5. When leaving: first compliant path in preference order; if none is
     compliant, the up path with the lowest loss, then lowest RTT
     ("best of the worst"); if nothing is up, None (traffic is blackholed).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .stats import PathStats


@dataclass(frozen=True)
class Sla:
    max_rtt_ms: float | None = None
    max_jitter_ms: float | None = None
    max_loss_pct: float | None = None

    def met_by(self, s: PathStats) -> bool:
        if not s.up:
            return False
        if self.max_loss_pct is not None and s.loss_pct > self.max_loss_pct:
            return False
        if self.max_rtt_ms is not None and (s.rtt_ms is None or s.rtt_ms > self.max_rtt_ms):
            return False
        return not (
            self.max_jitter_ms is not None and (s.jitter_ms is None or s.jitter_ms > self.max_jitter_ms)
        )


@dataclass
class ClassState:
    current: str | None = None
    violations: int = 0
    compliant_since: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Decision:
    path: str | None
    changed: bool
    reason: str


def decide(
    prefs: list[str],
    sla: Sla,
    stats: dict[str, PathStats],
    st: ClassState,
    now: float,
    violation_evals: int = 3,
    preempt_hold_s: float = 30.0,
) -> Decision:
    # Track how long each path has been continuously compliant.
    for p in prefs:
        if sla.met_by(stats[p]):
            st.compliant_since.setdefault(p, now)
        else:
            st.compliant_since.pop(p, None)

    cur = st.current
    if cur is not None and stats[cur].up:
        if sla.met_by(stats[cur]):
            st.violations = 0
            # Preempt back to a more preferred path after the hold-down.
            for p in prefs[: prefs.index(cur)]:
                since = st.compliant_since.get(p)
                if since is not None and now - since >= preempt_hold_s:
                    return _switch(st, p, "preempt_preferred")
            return Decision(cur, False, "sla_met")
        st.violations += 1
        if st.violations < violation_evals:
            return Decision(cur, False, f"sla_violation_{st.violations}_of_{violation_evals}")
        reason = "sla_violation"
    else:
        reason = "path_down" if cur is not None else "initial"

    for p in prefs:
        if sla.met_by(stats[p]):
            return _switch(st, p, reason)
    up = [p for p in prefs if stats[p].up]
    if up:
        best = min(up, key=lambda p: (stats[p].loss_pct, stats[p].rtt_ms or 1e9))
        return _switch(st, best, reason + ":no_compliant_path")
    return _switch(st, None, reason + ":no_path_up")


def _switch(st: ClassState, path: str | None, reason: str) -> Decision:
    changed = path != st.current
    st.current = path
    st.violations = 0
    return Decision(path, changed, reason)
