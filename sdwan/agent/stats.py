"""Sliding-window path statistics from SLA probes."""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import asdict, dataclass
from itertools import pairwise


@dataclass(frozen=True)
class PathStats:
    up: bool
    rtt_ms: float | None  # mean RTT of answered probes in the window
    jitter_ms: float | None  # mean absolute difference between consecutive RTTs
    loss_pct: float  # unanswered / sent, over the window
    samples: int

    def as_dict(self) -> dict:
        return asdict(self)


class ProbeWindow:
    """Keeps the last `size` probe results. A result is an RTT in ms, or None if
    the probe timed out. `down_after` consecutive timeouts mark the path down.
    Thread safe: the prober thread adds, the decision thread reads."""

    def __init__(self, size: int = 25, down_after: int = 5) -> None:
        self.size = size
        self.down_after = down_after
        self._results: deque[float | None] = deque(maxlen=size)
        self._lock = threading.Lock()

    def add(self, rtt_ms: float | None) -> None:
        with self._lock:
            self._results.append(rtt_ms)

    def stats(self) -> PathStats:
        with self._lock:
            res = list(self._results)
        if not res:
            return PathStats(up=False, rtt_ms=None, jitter_ms=None, loss_pct=100.0, samples=0)
        tail = res[-self.down_after :]
        up = not (len(tail) == self.down_after and all(r is None for r in tail))
        answered = [r for r in res if r is not None]
        loss = 100.0 * (len(res) - len(answered)) / len(res)
        rtt = sum(answered) / len(answered) if answered else None
        diffs = [abs(b - a) for a, b in pairwise(answered)]
        jitter = sum(diffs) / len(diffs) if diffs else (0.0 if answered else None)
        return PathStats(up=up, rtt_ms=rtt, jitter_ms=jitter, loss_pct=loss, samples=len(res))
