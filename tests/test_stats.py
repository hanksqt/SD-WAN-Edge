"""ProbeWindow: the sliding window every path decision reads."""

import pytest

from sdwan.agent.stats import PathStats, ProbeWindow


def window(results, size=25, down_after=5):
    w = ProbeWindow(size, down_after)
    for r in results:
        w.add(r)
    return w.stats()


def test_empty_window_is_down():
    assert window([]) == PathStats(up=False, rtt_ms=None, jitter_ms=None, loss_pct=100.0, samples=0)


def test_rtt_jitter_and_loss():
    s = window([10.0, 12.0, None, 11.0])
    assert s.up and s.samples == 4
    assert s.rtt_ms == pytest.approx(11.0)
    assert s.jitter_ms == pytest.approx((2 + 1) / 2)  # consecutive answered: |12-10|, |11-12|
    assert s.loss_pct == 25.0


def test_down_after_consecutive_timeouts_only():
    assert not window([10.0] * 10 + [None] * 5).up
    assert window([10.0] * 10 + [None] * 4).up
    assert window([None, None, 10.0, None, None, None, None]).up  # never 5 in a row at the tail


def test_a_single_answer_has_zero_jitter_and_no_answers_none():
    assert window([9.0]).jitter_ms == 0.0
    s = window([None] * 3)
    assert (s.rtt_ms, s.jitter_ms, s.loss_pct, s.up) == (None, None, 100.0, True)  # fewer than down_after


def test_window_keeps_only_the_last_size_results():
    s = window([None] * 30 + [5.0] * 25)
    assert (s.samples, s.loss_pct, s.up) == (25, 0.0, True)


def test_as_dict():
    assert window([4.0, 6.0]).as_dict() == {
        "up": True,
        "rtt_ms": 5.0,
        "jitter_ms": 2.0,
        "loss_pct": 0.0,
        "samples": 2,
    }
