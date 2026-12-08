"""decide(): the per-class path selection rules, in the order the module states them."""

from sdwan.agent.decide import ClassState, Sla, decide
from sdwan.agent.stats import PathStats

GOOD = PathStats(up=True, rtt_ms=16.0, jitter_ms=1.0, loss_pct=0.0, samples=25)
SLOW = PathStats(up=True, rtt_ms=40.0, jitter_ms=3.0, loss_pct=0.0, samples=25)
LOSSY = PathStats(up=True, rtt_ms=16.0, jitter_ms=1.0, loss_pct=10.0, samples=25)
DOWN = PathStats(up=False, rtt_ms=16.0, jitter_ms=1.0, loss_pct=20.0, samples=25)
VOICE = Sla(max_rtt_ms=150, max_jitter_ms=30, max_loss_pct=1)
PREFS = ["mpls", "inet"]


def run(seq, st=None, sla=VOICE, start=0.0):
    """Feed (mpls, inet) stats one second apart; returns every Decision."""
    st = st or ClassState()
    return st, [decide(PREFS, sla, {"mpls": m, "inet": i}, st, start + n) for n, (m, i) in enumerate(seq)]


def test_sla_met_by():
    assert VOICE.met_by(GOOD) and not VOICE.met_by(LOSSY) and not VOICE.met_by(DOWN)
    assert Sla().met_by(LOSSY)  # best effort: up is enough
    assert not Sla(max_rtt_ms=100).met_by(
        PathStats(up=True, rtt_ms=None, jitter_ms=None, loss_pct=100.0, samples=3)
    )


def test_initial_choice_is_the_first_compliant():
    _, ds = run([(GOOD, GOOD)])
    assert (ds[0].path, ds[0].changed, ds[0].reason) == ("mpls", True, "initial")
    _, ds = run([(LOSSY, GOOD)])
    assert (ds[0].path, ds[0].reason) == ("inet", "initial")


def test_hard_down_leaves_at_once():
    _, ds = run([(GOOD, GOOD), (DOWN, GOOD)])
    assert (ds[1].path, ds[1].changed, ds[1].reason) == ("inet", True, "path_down")


def test_brownout_needs_three_violations_in_a_row():
    _, ds = run([(GOOD, GOOD), (LOSSY, GOOD), (LOSSY, GOOD), (LOSSY, GOOD)])
    assert [d.reason for d in ds[1:]] == ["sla_violation_1_of_3", "sla_violation_2_of_3", "sla_violation"]
    assert [d.path for d in ds] == ["mpls", "mpls", "mpls", "inet"]


def test_one_good_evaluation_resets_the_count():
    _, ds = run([(GOOD, GOOD), (LOSSY, GOOD), (LOSSY, GOOD), (GOOD, GOOD), (LOSSY, GOOD), (LOSSY, GOOD)])
    assert all(d.path == "mpls" for d in ds)
    assert ds[-1].reason == "sla_violation_2_of_3"


def test_preempt_waits_for_the_hold_down():
    st, _ = run([(GOOD, GOOD), (DOWN, GOOD)])  # now on inet; mpls recovers at t=2
    ds = [decide(PREFS, VOICE, {"mpls": GOOD, "inet": GOOD}, st, t) for t in range(2, 34)]
    moved = [n + 2 for n, d in enumerate(ds) if d.changed]
    assert moved == [32]  # 30 s after mpls became compliant
    assert ds[30].reason == "preempt_preferred"


def test_preempt_clock_restarts_on_a_violation():
    st, _ = run([(GOOD, GOOD), (DOWN, GOOD)])
    for t in range(2, 20):
        decide(PREFS, VOICE, {"mpls": GOOD, "inet": GOOD}, st, t)
    decide(PREFS, VOICE, {"mpls": LOSSY, "inet": GOOD}, st, 20)  # one bad evaluation of mpls
    ds = {t: decide(PREFS, VOICE, {"mpls": GOOD, "inet": GOOD}, st, t) for t in range(21, 52)}
    assert [t for t, d in ds.items() if d.changed] == [51]


def test_best_of_the_worst_when_nothing_complies():
    worse = PathStats(up=True, rtt_ms=200.0, jitter_ms=5.0, loss_pct=0.0, samples=25)
    _, ds = run([(LOSSY, worse)])
    assert (ds[0].path, ds[0].reason) == ("inet", "initial:no_compliant_path")  # lowest loss wins
    tie = PathStats(up=True, rtt_ms=10.0, jitter_ms=1.0, loss_pct=10.0, samples=25)
    _, ds = run([(LOSSY, tie)])
    assert ds[0].path == "inet"  # same loss, lower RTT


def test_nothing_up_is_no_path():
    st, ds = run([(GOOD, GOOD), (DOWN, DOWN)])
    assert (ds[1].path, ds[1].changed, ds[1].reason) == (None, True, "path_down:no_path_up")
    d = decide(PREFS, VOICE, {"mpls": GOOD, "inet": GOOD}, st, 5)
    assert (d.path, d.reason) == ("mpls", "initial")
