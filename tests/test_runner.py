"""The scenario loader, the runner and the report (phase 8), against a FakeLab and a fake clock."""

from __future__ import annotations

import json

import pytest
from fakelab import INTENT, REPO, TOPOLOGY, FakeLab

from sdwan import cli as top
from sdwan.cli import main
from sdwan.intent import IntentError
from sdwan.labctl import cli as labcli
from sdwan.labctl import lab as labmod
from sdwan.labctl import report
from sdwan.labctl.impair import PROFILES, impair_cmd
from sdwan.labctl.lab import Lab, LabError
from sdwan.labctl.runner import RESET_TIMEOUT, VOIP_SETTLE, Outcome, Runner
from sdwan.labctl.scenarios import GROUPS, ScenarioError, load, parse, select

NODES = list(TOPOLOGY["topology"]["nodes"])
A = INTENT.data["app_classes"]
PREFERRED = {c: A[c]["prefer"][0] for c in INTENT.classes}
DEFAULT_INTENT = REPO / "intents" / "intent.yaml"
VOICE_STATS = {
    "loss_pct": 0.0,
    "max_gap_ms": 0.0,
    "jitter_ms": 0.4,
    "latency_ms": 8.3,
    "mos": 4.41,
    "received": 500,
}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def state(site, changes=None, policy=None, switches=None):
    """/state with every class on its preferred path, except (peer, class): (path, reason) changes."""
    changes, switches = changes or {}, switches or {}
    classes = {}
    for peer in INTENT.peers_of(site):
        classes[peer] = {}
        for c in INTENT.classes:
            path, reason = changes.get((peer, c), (PREFERRED[c], "sla_met"))
            classes[peer][c] = {"path": path, "reason": reason, "switches": switches.get((peer, c), 0)}
    pol = {"version": "cff62cd70e29", "source": "bootstrap", "controller_ok": True} | (policy or {})
    return {"site": site, "classes": classes, "policy": pol}


class RunnerLab(FakeLab):
    """Scripted /state over the clock; every lab action recorded with its time."""

    def __init__(self, clock, responder=None, agents=True):
        super().__init__(responder or (lambda n, c: (0, "", "")))
        self.clock, self.agents = clock, agents
        self.states: dict = {}  # site -> dict, or callable(t) -> dict (None: agent down)
        self.voip: dict = {}
        self.logs: dict = {}  # (node, file) -> text
        self.actions: list[tuple] = []

    def act(self, *a):
        self.actions.append((round(self.clock() - 1000, 2), *a))

    def kinds(self):
        return [a[1] for a in self.actions]

    def state(self, site):
        s = self.states.get(site, state(site))
        s = s(self.clock()) if callable(s) else s
        if s is None:
            raise LabError(f"GET http://{site}:9101/state: connection refused")
        return s

    def agents_enabled(self):
        return self.agents

    def impair(self, site, transport, profile):
        impair_cmd(self.intent, site, transport, profile)  # validates the names
        self.act("impair", site, transport, profile)

    def clear(self, site=None, transport=None):
        self.act("clear", site, transport)

    def qos(self, mode, sites):
        self.act("qos", mode, tuple(sites))

    def push_intent(self, path, lint=True):
        self.act("push_intent", str(path), *(() if lint else ("unlinted",)))

    def docker(self, cmd, node):
        self.act("docker", cmd, node)

    def voip_reset(self, stream):
        self.act("voip_reset", stream)

    def voip_stats(self, stream):
        return self.voip.get(stream)

    def log_offset(self, node, file):
        return len(self.logs.get((node, file), ""))

    def log_since(self, node, file, offset):
        return self.logs.get((node, file), "")[offset:]


def after(lab, kind, delay, site="br1", changes=None, **kw):
    """br1's /state changes `delay` seconds after the last `kind` action (impair, clear...)."""
    changes = changes or {("hub", "voice"): ("inet", "path_down")}

    def f(t):
        ts = [a[0] + 1000 for a in lab.actions if a[1] == kind and (kind != "impair" or a[4] != "baseline")]
        return state(site, changes, **kw) if ts and t >= ts[-1] + delay else state(site)

    lab.states[site] = f


def one(*steps, **kw) -> object:
    raw = {"id": kw.pop("id", "T1"), "title": "test", "group": "core", "steps": list(steps), **kw}
    return parse({"scenarios": [raw]}, INTENT, NODES)[0]


def runner(lab, clock, **kw):
    lines: list[str] = []
    r = Runner(lab, DEFAULT_INTENT, clock=clock, sleep=clock.sleep, say=lines.append, **kw)
    r.lines = lines
    return r


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def lab(clock):
    return RunnerLab(clock)


# ---- The scenario file -----------------------------------------------------------------
def test_the_real_scenario_file_loads():
    sc = load(REPO / "verify" / "scenarios.yaml", INTENT, NODES)
    assert len(sc) == 22
    assert [s.id for s in select(sc, "slow")] == ["B06", "L01"]
    assert select(sc, "break")[-1].id == "B01" and select(sc, "break")[-1].destructive
    s09 = next(s for s in sc if s.id == "S09")
    assert s09.keep_state_from == "S08"


def test_select_only_picks_across_groups_in_file_order():
    sc = load(REPO / "verify" / "scenarios.yaml", INTENT, NODES)
    assert [s.id for s in select(sc, "core", ["B02", "S01"])] == ["S01", "B02"]
    assert len(select(sc, "all")) == 22
    with pytest.raises(ScenarioError, match="unknown scenario S99"):
        select(sc, "core", ["S99"])


def problems(*steps, extra=None, **kw):
    raw = {"id": "T1", "title": "test", "group": "core", "steps": list(steps), **kw}
    with pytest.raises(ScenarioError) as exc:
        parse({"scenarios": [raw, *(extra or [])]}, INTENT, NODES)
    return exc.value.problems


def test_unknown_step_argument_and_missing_argument():
    assert problems({"teleport": {"node": "br1"}}) == ["T1 step 1: unknown step 'teleport'"]
    assert problems({"exec": {"node": "br1", "cmd": "true", "expect": 0}}) == [
        "T1 step 1 (exec): unknown argument expect"
    ]
    assert problems({"wait_class": {"site": "br1", "peer": "hub", "class": "voice", "path": "inet"}}) == [
        "T1 step 1 (wait_class): missing argument timeout"
    ]


def test_wrong_types_and_bad_regex():
    assert problems(
        {"sleep": "3s"},
        {"exec": {"node": "br1", "cmd": "true", "expect_out": "dev ("}},
        {"impair": {"site": "br1", "transport": "mpls", "profile": "earthquake"}},
    ) == [
        "T1 step 1 (sleep): must be a number >= 0",
        "T1 step 2 (exec): expect_out is not a valid regex: missing ), unterminated subpattern at position 4",
        "T1 step 3 (impair): profile must be one of baseline, blackout, brownout, lossy, slow",
    ]


def test_names_the_intent_and_topology_dont_know():
    assert problems(
        {"exec": {"node": "br9", "cmd": "true"}},
        {"wait_class": {"site": "br1", "peer": "br2", "class": "video", "path": "lte", "timeout": 3}},
        {"route_get": {"node": "isp-a", "dst": "10.0.10.10", "mark": "0x100", "expect_dev": "eth2"}},
        {"voip_start": {"from": "hub", "stream": 1, "seconds": 5}},
    ) == [
        "T1 step 1 (exec): unknown node br9",
        "T1 step 2 (wait_class): br2 is not a peer of br1",
        "T1 step 2 (wait_class): unknown transport lte",
        "T1 step 2 (wait_class): unknown class video",
        "T1 step 3 (route_get): isp-a is not an edge",
        "T1 step 4 (voip_start): from must be a branch (br1, br2)",
    ]


def test_duplicate_id_and_keep_state_from_order():
    later = {"id": "T1", "title": "again", "group": "core", "steps": [{"sleep": 1}], "keep_state_from": "T9"}
    assert problems({"sleep": 1}, extra=[later]) == [
        "T1: duplicate id",
        "T1: keep_state_from T9 must name an earlier scenario",
    ]


def test_destructive_must_be_last_in_its_group():
    after_it = {"id": "T2", "title": "after", "group": "core", "steps": [{"sleep": 1}]}
    assert problems({"sleep": 1}, destructive=True, extra=[after_it]) == [
        "T1: destructive, so it must be the last core scenario"
    ]
    other_group = {**after_it, "group": "slow"}
    assert parse(
        {
            "scenarios": [
                {"id": "T1", "title": "t", "group": "core", "steps": [{"sleep": 1}], "destructive": True},
                other_group,
            ]
        },
        INTENT,
        NODES,
    )[0].destructive


def test_voip_check_needs_its_stream_started_first():
    assert problems({"voip_check": {"stream": 7}}) == [
        "T1 step 1 (voip_check): stream 7 isn't started before it"
    ]


def test_yaml_booleans_as_keys_get_a_hint():
    assert problems(
        {"flap": {"site": "br1", "transport": "mpls", "profile": "lossy", True: 2, False: 2, "cycles": 2}}
    ) == [
        "T1 step 1 (flap): missing argument on_s",
        "T1 step 1 (flap): missing argument off_s",
        "T1 step 1 (flap): unknown argument True (YAML reads unquoted on/off/yes/no as booleans)",
        "T1 step 1 (flap): unknown argument False (YAML reads unquoted on/off/yes/no as booleans)",
    ]


def test_capture_and_wait_policy_need_a_bound():
    assert problems(
        {"capture": {"node": "isp-a", "iface": "eth2", "filter": "esp", "seconds": 3}},
        {"wait_policy": {"site": "br1", "timeout": 5}},
    ) == [
        "T1 step 1 (capture): needs min, max or both",
        "T1 step 2 (wait_policy): needs version, controller_ok or both",
    ]


def test_defaults_must_match_the_intent():
    with pytest.raises(ScenarioError) as exc:
        parse(
            {
                "defaults": {"dc_srv": "10.0.10.99"},
                "scenarios": [{"id": "T", "title": "t", "group": "core", "steps": [{"sleep": 1}]}],
            },
            INTENT,
            NODES,
        )
    assert exc.value.problems[0] == "defaults: dc_srv is '10.0.10.99', the intent says '10.0.10.10'"


def test_cli_choices_match_labctl():
    assert top.PROFILES == list(PROFILES)
    assert top.QOS_MODES == list(labmod.QOS_MODES)
    assert top.GROUPS == [*GROUPS, "all"]


# ---- Runner rules ----------------------------------------------------------------------
def test_reset_before_every_scenario(lab, clock):
    r = runner(lab, clock)
    r.run([one({"sleep": 1}), one({"sleep": 1}, id="T2")])
    resets = [a[1:] for a in lab.actions]
    assert resets[:3] == [
        ("clear", None, None),
        ("qos", "on", ("hub", "br1", "br2")),
        ("docker", "unpause", "ctl"),
    ]
    assert resets.count(("clear", None, None)) == 3  # before each scenario, and restore after the run


def test_reset_waits_for_preferred_paths(lab, clock):
    after(lab, "clear", 4.0, changes={})  # back on preferred paths 4 s after the clear
    lab.states["br1"] = lambda t: (
        state("br1", {("hub", "voice"): ("inet", "path_down")}) if t < 1004.05 else state("br1")
    )
    o = runner(lab, clock).run([one({"sleep": 1})])[0]
    assert o.ok and o.duration_s == pytest.approx(5.1, abs=0.11)


def test_reset_gives_up_after_45_s(lab, clock):
    lab.states["br2"] = state("br2", {("hub", "bulk"): ("mpls", "path_down")})
    o = runner(lab, clock).run([one({"sleep": 1})])[0]
    assert not o.ok
    assert o.failure == f"reset: not within {RESET_TIMEOUT}s: not on the preferred path: br2/hub/bulk on mpls"
    assert "sleep" not in lab.kinds()


def test_reset_skips_the_path_wait_without_agents(clock):
    lab = RunnerLab(clock, agents=False)
    lab.states["br1"] = None  # /state would fail
    assert runner(lab, clock).run([one({"sleep": 1})])[0].ok


def test_a_failed_step_skips_the_rest_and_cleanup_always_runs(lab, clock):
    sc = one(
        {"exec": {"node": "br1", "cmd": "false-thing", "expect_rc": 0}},
        {"impair": {"site": "br1", "transport": "mpls", "profile": "blackout"}},
        cleanup=[{"docker": {"cmd": "unpause", "node": "ctl"}}, {"push_intent": "intents/intent.yaml"}],
    )
    lab.responder = lambda n, c: (1, "", "boom") if c == "false-thing" else (0, "", "")
    o = runner(lab, clock).run([sc])[0]
    assert not o.ok and o.failure == "step 1 exec: rc 1, want 0: boom"
    assert ("impair", "br1", "mpls", "blackout") not in [a[1:] for a in lab.actions]
    assert lab.kinds().count("push_intent") == 1  # cleanup's


def test_every_cleanup_step_runs_even_after_one_fails(lab, clock):
    sc = one(
        {"sleep": 1},
        cleanup=[{"exec": {"node": "br2", "cmd": "bad"}}, {"docker": {"cmd": "unpause", "node": "ctl"}}],
    )
    lab.responder = lambda n, c: (2, "", "no") if c == "bad" else (0, "", "")
    o = runner(lab, clock).run([sc])[0]
    assert not o.ok and o.failure == "" and o.cleanup_failure == "cleanup 1 exec: rc 2, want 0: no"
    assert lab.kinds().count("docker") == 3  # reset, cleanup, restore


def test_keep_state_from_skips_the_reset(lab, clock):
    first = one({"impair": {"site": "br1", "transport": "mpls", "profile": "brownout"}}, id="S08")
    second = parse(
        {"scenarios": [
            {"id": "S08", "title": "t", "group": "core", "steps": [{"sleep": 1}]},
            {"id": "S09", "title": "t", "group": "core", "steps": [{"sleep": 1}], "keep_state_from": "S08"},
        ]},
        INTENT, NODES,
    )[1]  # fmt: skip
    r = runner(lab, clock)
    outcomes = r.run([first, second])
    assert [o.ok for o in outcomes] == [True, True]
    assert lab.kinds() == ["clear", "qos", "docker", "impair", "clear", "docker"]  # one reset, then restore


def test_keep_state_from_needs_its_scenario_to_pass_just_before(lab, clock):
    s09 = parse(
        {"scenarios": [
            {"id": "S08", "title": "t", "group": "core", "steps": [{"sleep": 1}]},
            {"id": "S09", "title": "t", "group": "core", "steps": [{"sleep": 1}], "keep_state_from": "S08"},
        ]},
        INTENT, NODES,
    )[1]  # fmt: skip
    o = runner(lab, clock).run([s09])[0]
    assert not o.ok and o.failure == "start: needs S08 to pass just before it in this run"


def test_a_pushed_intent_is_replaced_by_the_default_at_the_next_reset(lab, clock):
    sc1 = one({"push_intent": "intents/demos/voice-prefers-inet.yaml"})
    sc2 = one({"push_intent": "intents/intent.yaml"}, id="T2")
    runner(lab, clock).run([sc1, sc2])
    pushes = [a[2:] for a in lab.actions if a[1] == "push_intent"]
    assert pushes == [
        ("intents/demos/voice-prefers-inet.yaml", "unlinted"),  # a step: the controller does the linting
        (str(DEFAULT_INTENT),),  # the reset
        ("intents/intent.yaml", "unlinted"),
    ]


def test_restore_after_the_run_republishes_the_default(lab, clock):
    runner(lab, clock).run([one({"push_intent": "intents/demos/voice-prefers-inet.yaml"})])
    assert lab.actions[-1][1:] == ("push_intent", str(DEFAULT_INTENT))
    assert lab.actions[-2][1:] == ("docker", "unpause", "ctl")


# ---- wait_class, hold_class, timing -------------------------------------------------------
IMPAIR = {"impair": {"site": "br1", "transport": "mpls", "profile": "blackout"}}


def wait_voice(path="inet", timeout=3, **kw):
    return {
        "wait_class": {"site": "br1", "peer": "hub", "class": "voice", "path": path, "timeout": timeout, **kw}
    }


def test_wait_class_passes_and_records_seconds_since_the_impair(lab, clock):
    after(lab, "impair", 1.25)
    o = runner(lab, clock).run([one({"sleep": 3}, IMPAIR, wait_voice(record="failover_s"))])[0]
    assert o.ok and o.records == {"failover_s": 1.3}


def test_wait_class_times_out(lab, clock):
    after(lab, "impair", 5)
    o = runner(lab, clock).run([one(IMPAIR, wait_voice())])[0]
    assert not o.ok and o.failure == "step 2 wait_class: not within 3s: voice on mpls (sla_met)"


def test_wait_class_respects_min(lab, clock):
    after(lab, "impair", 2.05)
    o = runner(lab, clock).run([one(IMPAIR, wait_voice(timeout=10, min=5, record="t"))])[0]
    assert not o.ok and o.failure == "step 2 wait_class: after 2.1s, sooner than the 5s minimum"
    assert o.records == {"t": 2.1}


def test_wait_class_measures_from_since(lab, clock):
    """S09: clear, hold 25 s on inet, then back to mpls at least 28 s after the clear."""
    lab.states["br1"] = None

    def br1(t):
        clears = [a[0] + 1000 for a in lab.actions if a[1] == "clear" and a[2] == "br1"]
        on_inet = state("br1", {("hub", "voice"): ("inet", "sla_violation")})
        return (
            state("br1", {("hub", "voice"): ("mpls", "preempt_preferred")})
            if clears and t >= clears[-1] + 30.05
            else on_inet
        )

    lab.states["br1"] = br1
    sc = one(
        IMPAIR,
        {"clear": {"site": "br1", "transport": "mpls"}},
        {"hold_class": {"site": "br1", "peer": "hub", "class": "voice", "path": "inet", "seconds": 25}},
        wait_voice("mpls", timeout=25, record="preempt_s", since="clear", min=28, reason="preempt_preferred"),
    )
    lab.agents = False  # br1 starts off its preferred path here
    o = runner(lab, clock).run([sc])[0]
    assert o.ok, o.failure
    assert o.records == {"preempt_s": 30.1}


def test_wait_class_reason_must_match(lab, clock):
    after(lab, "impair", 0.5, changes={("hub", "voice"): ("inet", "path_down")})
    o = runner(lab, clock).run([one(IMPAIR, wait_voice(reason="sla_violation"))])[0]
    assert not o.ok and o.failure.endswith("voice on inet (path_down)")


def test_wait_class_for_no_path(lab, clock):
    after(lab, "impair", 0.5, changes={("hub", "default"): (None, "no_path")})
    step = {"wait_class": {"site": "br1", "peer": "hub", "class": "default", "path": None, "timeout": 3}}
    assert runner(lab, clock).run([one(IMPAIR, step)])[0].ok


def test_an_agent_that_doesnt_answer_yet_is_not_a_failure(lab, clock):
    def br1(t):
        if t < 1001.05:
            return None  # restarting
        return state("br1", {("hub", "voice"): ("inet", "path_down")})

    lab.agents = False
    lab.states["br1"] = br1
    o = runner(lab, clock).run([one(wait_voice(record="t"))])[0]
    assert o.ok and o.records == {"t": 1.1}


def test_hold_class_fails_when_the_class_leaves(lab, clock):
    after(lab, "impair", 2.05)
    step = {"hold_class": {"site": "br1", "peer": "hub", "class": "voice", "path": "mpls", "seconds": 10}}
    o = runner(lab, clock).run([one(IMPAIR, step)])[0]
    assert not o.ok and o.failure == "step 2 hold_class: after 2.1s: voice on inet (path_down)"


# ---- The other steps ---------------------------------------------------------------------
def test_exec_expectations(lab, clock):
    out = {"ip route show default": "", "ip route get 203.0.113.2": "203.0.113.2 dev eth3 src 203.0.113.6\n"}
    lab.responder = lambda n, c: (0, out.get(c, "default via 1.1.1.1 dev eth0\n"), "")
    ok = one(
        {"exec": {"node": "br1", "cmd": "ip route show default", "expect_out": "^$"}},
        {
            "exec": {
                "node": "br1",
                "cmd": "ip route get 203.0.113.2",
                "expect_out": "dev eth3",
                "expect_not": "eth2",
            }
        },
    )
    assert runner(lab, clock).run([ok])[0].ok
    bad = one({"exec": {"node": "br2", "cmd": "ip route show default x", "expect_out": "^$"}})
    assert runner(lab, clock).run([bad])[0].failure.startswith("step 1 exec: output doesn't match '^$'")


def test_exec_expect_count(lab, clock):
    sas = (REPO / "tests" / "fixtures" / "list-sas-hub.txt").read_text()
    lab.responder = lambda n, c: (0, sas, "")
    step = {
        "exec": {
            "node": "hub",
            "cmd": "swanctl --list-sas --noblock",
            "expect_count": {"regex": "INSTALLED, TUNNEL", "min": 4},
        }
    }
    assert runner(lab, clock).run([one(step)])[0].ok
    step["exec"]["expect_count"]["min"] = 5
    assert (
        runner(lab, clock).run([one(step)])[0].failure
        == "step 1 exec: 4 matches of 'INSTALLED, TUNNEL', want 5"
    )


def test_wait_ike_down_records_from_the_impair(lab, clock):
    """B06: IKE DPD notices a dead path much later than the probes do."""
    sas = (REPO / "tests" / "fixtures" / "list-sas-br1.txt").read_text()
    down = sas.replace("hub-mpls: #1, ESTABLISHED", "hub-mpls: #1, DELETING")

    def respond(n, c):
        t = [a[0] for a in lab.actions if a[1] == "impair"]
        return 0, down if t and clock.t >= 1000 + t[-1] + 150.05 else sas, ""

    lab.responder = respond
    step = {
        "wait_ike": {
            "node": "br1",
            "conns": ["hub-mpls"],
            "state": "not ESTABLISHED",
            "timeout": 240,
            "record": "dpd_s",
            "min": 100,
        }
    }
    o = runner(lab, clock).run([one(IMPAIR, step)])[0]
    assert o.ok and o.records == {"dpd_s": 150.1}


def test_voip_start_and_check(lab, clock):
    lab.voip[7] = VOICE_STATS
    sc = one(
        {"voip_start": {"from": "br1", "stream": 7, "seconds": 20}},
        {"voip_check": {"stream": 7, "max_gap_ms": 3000, "min_mos": 4.3, "record": "voice"}},
    )
    o = runner(lab, clock).run([sc])[0]
    assert o.ok and o.records["voice"]["mos"] == 4.41
    assert ("br1-host", "sdwan voip send --src 10.1.20.10 --dst 10.0.10.10 --stream 7 --duration 20") in [
        c[1:] for c in lab.calls if c[0] == "bg"
    ]
    assert lab.kinds()[3] == "voip_reset"
    assert clock.t == pytest.approx(1000 + 20 + VOIP_SETTLE)


def test_voip_check_bounds_and_silence(lab, clock):
    lab.voip[5] = VOICE_STATS | {"loss_pct": 2.5, "mos": 4.1}
    sc = one(
        {"voip_start": {"from": "br2", "stream": 5, "seconds": 1}},
        {"voip_check": {"stream": 5, "max_loss_pct": 0.5, "min_mos": 4.3}},
    )
    assert runner(lab, clock).run([sc])[0].failure == "step 2 voip_check: loss % 2.5 > 0.5; MOS 4.1 < 4.3"
    lab.voip[5] = VOICE_STATS | {"received": 0}
    assert (
        runner(lab, clock).run([sc])[0].failure == "step 2 voip_check: the receiver saw nothing from stream 5"
    )


def test_route_get_asks_as_forwarded_traffic(lab, clock):
    lab.responder = lambda n, c: (0, "10.0.10.10 from 10.1.10.10 dev vti-mpls table 110 mark 0x100\n", "")
    step = {"route_get": {"node": "br1", "dst": "10.0.10.10", "mark": "0x100", "expect_dev": "vti-mpls"}}
    assert runner(lab, clock).run([one(step)])[0].ok
    assert ("br1", "ip route get 10.0.10.10 from 10.1.10.10 iif eth1.10 mark 0x100") in lab.calls


def test_state_step(lab, clock):
    lab.agents = False  # off its preferred path from the start: the reset would wait
    lab.states["hub"] = state("hub", {("br1", "voice"): ("inet", "path_down")})
    step = {"state": {"site": "hub", "peer": "br1", "expect": {"voice": "mpls", "bulk": "inet"}}}
    assert runner(lab, clock).run([one(step)])[0].failure == "step 1 state: voice on inet, want mpls"


def test_switches_mark_and_check(lab, clock):
    count = {"n": 1}
    lab.states["br1"] = lambda t: state("br1", switches={("hub", "voice"): count["n"]})
    sc = one(
        {"switches_mark": {"site": "br1", "peer": "hub", "class": "voice"}},
        {
            "flap": {
                "site": "br1",
                "transport": "mpls",
                "profile": "lossy",
                "on_s": 2,
                "off_s": 2,
                "cycles": 3,
            }
        },
        {"switches_check": {"site": "br1", "peer": "hub", "class": "voice", "max": 2}},
    )
    r = runner(lab, clock)
    count["n"] = 1
    lab.actions.clear()

    def bump(*a):
        count["n"] += 1

    r.sleep = lambda s: (clock.sleep(s), bump()) if s == 2 else clock.sleep(s)
    o = r.run([sc])[0]
    assert not o.ok and o.failure == "step 3 switches_check: 6 switches, at most 2"
    flaps = [a[1:] for a in lab.actions if a[1] == "impair"]
    assert flaps == [("impair", "br1", "mpls", "lossy"), ("impair", "br1", "mpls", "baseline")] * 3


def test_chaos_is_seeded(lab, clock):
    step = {
        "chaos": {
            "site": "br1",
            "profiles": ["brownout", "blackout"],
            "every": 60,
            "hold": 20,
            "seconds": 300,
            "seed": 7,
        }
    }

    def picks():
        lab.actions.clear()
        runner(lab, clock).run([one(step)])
        return [a[1:] for a in lab.actions if a[1] == "impair" and a[4] != "baseline"]

    first = picks()
    assert len(first) == 5 and first == picks()


def test_wait_log_only_sees_lines_after_the_start(lab, clock):
    key = ("br2", "/var/log/charon.log")
    lab.logs[key] = "old NO_PROPOSAL_CHOSEN\n"
    step = {
        "wait_log": {
            "node": "br2",
            "file": "/var/log/charon.log",
            "regex": "NO_PROPOSAL_CHOSEN",
            "timeout": 2,
        }
    }
    assert runner(lab, clock).run([one(step)])[0].failure.startswith("step 1 wait_log: not within 2s")
    sc = one({"exec": {"node": "br2", "cmd": "rekey"}}, step)
    lab.responder = lambda n, c: (
        lab.logs.update({key: lab.logs[key] + "new NO_PROPOSAL_CHOSEN\n"}),
        (0, "", ""),
    )[1]
    assert runner(lab, clock).run([sc])[0].ok


def test_wait_policy(lab, clock):
    lab.states["br1"] = lambda t: state("br1", policy={"controller_ok": t < 1003})
    step = {"wait_policy": {"site": "br1", "controller_ok": False, "timeout": 20, "record": "down_s"}}
    o = runner(lab, clock).run([one(step)])[0]
    assert o.ok and o.records == {"down_s": 3.0}


def test_capture_counter_host_and_iperf(lab, clock):
    lab.captures = {("isp-a", "eth2"): 7}
    counter = "table inet sdwan {\n counter leak {\n packets 3 bytes 252\n }\n}\n"
    lab.responder = lambda n, c: (0, IPERF_CONNS if c.startswith("ss ") else counter, "")
    sc = one(
        {"capture": {"node": "isp-a", "iface": "eth2", "filter": "ip proto 50", "seconds": 3, "min": 5}},
        {"iperf": {"from": "br1", "seconds": 20}},
        {"host": "bash scripts/revoke.sh br2"},
        {"counter": {"node": "br1", "name": "leak", "max": 0}},
    )
    hosts = []
    o = runner(lab, clock, host=lambda cmd: hosts.append(cmd) or 0).run([sc])[0]
    assert o.failure == "step 4 counter: 3 packets, at most 0"
    assert hosts == ["bash scripts/revoke.sh br2"]
    assert ("bg", "br1-host", "iperf3 -c 10.0.10.10 -p 5201 -t 20 -B 10.1.10.10") in lab.calls


IPERF_CONNS = "0 0 10.1.10.10:40100 10.0.10.10:5201\n0 0 10.1.10.10:40102 10.0.10.10:5201\n"


def test_iperf_that_never_starts_fails_the_step(lab, clock):
    calls = []
    lab.responder = lambda n, c: (
        calls.append(c) or (0, IPERF_CONNS.splitlines()[0] + "\n", "")
    )  # control only: busy
    o = runner(lab, clock).run([one({"iperf": {"from": "br1", "seconds": 16}})])[0]
    assert o.failure == (
        "step 1 iperf: not within 3.0s: iperf3 to 10.0.10.10 isn't running (1 connections); is the server busy?"
    )
    assert calls[0] == "ss -Htn state established '( dport = :5201 )'"


# ---- Report and CLI ----------------------------------------------------------------------
def test_report_md_and_json(tmp_path):
    outcomes = [
        Outcome(
            "S07", "Blackout | failover", "core", True, 12.3, {"failover_s": 1.3, "voice": VOICE_STATS | {}}
        ),
        Outcome(
            "S08",
            "Brownout",
            "core",
            False,
            15.0,
            {},
            "step 2 wait_class: not within 15s",
            "cleanup 1 exec: rc 1",
        ),
    ]
    md, js = report.write(outcomes, "core", tmp_path / "r" / "scenarios-core.md")
    text = md.read_text()
    assert "1 of 2 passed in 27 s." in text
    assert "| S07 | Blackout \\| failover | PASS | 12.3 s |  |" in text
    assert (
        "| S08 | Brownout | FAIL | 15.0 s | step 2 wait_class: not within 15s (cleanup: cleanup 1 exec: rc 1) |"
        in text
    )
    assert text.endswith(
        "## Recorded\n\n| ID | Record | Value |\n|---|---|---|\n| S07 | failover_s | 1.3 |\n"
        "| S07 | voice | loss 0.0%, gap 0.0 ms, jitter 0.4 ms, latency 8.3 ms, MOS 4.41 |\n"
    )
    assert "## Recorded" not in report.render_md(outcomes[1:], "core")
    data = json.loads(js.read_text())
    assert (data["passed"], data["failed"], data["scenarios"][0]["records"]["failover_s"]) == (1, 1, 1.3)


@pytest.fixture
def cli_lab(monkeypatch, tmp_path):
    def install(lab, scenarios_text):
        f = tmp_path / "scenarios.yaml"
        f.write_text(scenarios_text)
        monkeypatch.setattr(labcli, "SCENARIOS", str(f))
        monkeypatch.setattr(Lab, "from_files", classmethod(lambda cls, *a: lab))
        return tmp_path / "out.md"

    return install


def test_cli_scenarios_runs_and_reports(cli_lab, capsys):
    clock = Clock()
    lab = RunnerLab(clock, agents=False)
    out = cli_lab(
        lab, "scenarios:\n  - {id: X1, title: x, group: core, steps: [{exec: {node: br1, cmd: 'true'}}]}\n"
    )
    assert main(["lab", "scenarios", "--report", str(out)]) == 0
    assert "PASS  X1  x" in capsys.readouterr().out
    assert out.exists() and out.with_suffix(".json").exists()


def test_cli_scenarios_bad_file_exits_3_before_touching_the_lab(cli_lab, capsys):
    lab = RunnerLab(Clock())
    lab._running = lambda: pytest.fail("the lab was touched")
    cli_lab(lab, "scenarios:\n  - {id: X1, title: x, group: core, steps: [{nap: 3}]}\n")
    assert main(["lab", "scenarios"]) == 3
    assert "X1 step 1: unknown step 'nap'" in capsys.readouterr().err


def test_cli_scenarios_unknown_only_exits_3(cli_lab, capsys):
    cli_lab(RunnerLab(Clock()), "scenarios:\n  - {id: X1, title: x, group: core, steps: [{sleep: 1}]}\n")
    assert main(["lab", "scenarios", "--only", "X1,X2"]) == 3
    assert "unknown scenario X2" in capsys.readouterr().err


def test_publish_intent_lints_unless_told_not_to(tmp_path):
    broken = REPO / "intents" / "demos" / "broken.yaml"
    with pytest.raises(IntentError, match="marks must be unique"):
        labmod.publish_intent(broken, tmp_path)
    assert not (tmp_path / "intent.yaml").exists()
    assert labmod.publish_intent(broken, tmp_path, lint=False) is None
    assert (tmp_path / "intent.yaml").read_bytes() == broken.read_bytes()
    assert labmod.publish_intent(DEFAULT_INTENT, tmp_path).policy()["version"] == "cff62cd70e29"
