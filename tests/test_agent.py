"""The agent's decision round with a fake route runner and windows filled by hand,
plus /state, the decision log, /metrics and the HTTP endpoints."""

import json
import subprocess
import urllib.error
import urllib.request

import pytest
from fakelab import INTENT, REPO

from sdwan.agent import main as agent_main
from sdwan.agent.main import Agent, run_agent
from sdwan.agent.metrics import render_metrics, serve
from sdwan.render import render_site

METRIC_NAMES = [
    "sdwan_path_up", "sdwan_path_rtt_ms", "sdwan_path_jitter_ms", "sdwan_path_loss_pct", "sdwan_class_path",
    "sdwan_path_switches_total", "sdwan_ike_sa_up", "sdwan_policy_info", "sdwan_controller_reachable",
]  # fmt: skip


class Runner:
    def __init__(self):
        self.calls, self.fail = [], set()

    def __call__(self, argv):
        cmd = " ".join(argv)
        self.calls.append(cmd)
        bad = any(f in cmd for f in self.fail)
        return subprocess.CompletedProcess(
            argv, 2 if bad else 0, "", "RTNETLINK answers: File exists" if bad else ""
        )


class Clock:
    def __init__(self):
        self.t = 500.0

    def __call__(self):
        return self.t


def cfg_for(site, tmp_path):
    cfg = json.loads(render_site(INTENT, site)["agent.json"])
    cfg["controller"]["cache"] = str(tmp_path / "policy.json")
    return cfg


@pytest.fixture
def br1(tmp_path):
    run, clock, lines = Runner(), Clock(), []
    a = Agent(
        cfg_for("br1", tmp_path), run=run, clock=clock, wall=lambda: 1796723412.25, write_log=lines.append
    )
    a.runner, a.lines, a.fake_clock = run, lines, clock
    return a


def fill(agent, peer, transport, results):
    for r in results:
        agent.windows[peer, transport].add(r)


def healthy(agent, peers=("hub",)):
    for p in peers:
        fill(agent, p, "mpls", [16.0] * 25)
        fill(agent, p, "inet", [40.0] * 25)


def classes(agent, peer="hub"):
    return {c: agent.class_state[peer, c].current for c in agent.classes}


def tick(agent, dt):
    agent.fake_clock.t += dt
    return agent.tick(agent.fake_clock.t)


def test_nothing_happens_during_warmup(br1):
    healthy(br1)
    assert tick(br1, 2.9) == [] and br1.runner.calls == []
    assert br1.snapshot()["classes"]["hub"]["voice"] == {"path": None, "reason": "warmup", "switches": 0}


def test_first_round_programs_every_class_on_its_preferred_path(br1):
    healthy(br1)
    entries = tick(br1, 3)
    assert classes(br1) == {"voice": "mpls", "interactive": "mpls", "bulk": "inet", "default": "inet"}
    assert br1.runner.calls == [
        f"ip route replace {p} dev {dev} table {t}"
        for t, dev in ((110, "vti-mpls"), (120, "vti-mpls"), (130, "vti-inet"), (140, "vti-inet"))
        for p in ("10.0.0.0/16", "10.2.0.0/16")
    ]
    assert [e["reason"] for e in entries] == ["initial"] * 4
    assert all(v == 0 for v in br1.switches.values())  # the first decision isn't a switch


def test_five_lost_mpls_probes_move_voice_and_interactive(br1):
    healthy(br1)
    tick(br1, 3)
    br1.runner.calls.clear()
    fill(br1, "hub", "mpls", [None] * 5)
    entries = tick(br1, 1)
    assert classes(br1) == {"voice": "inet", "interactive": "inet", "bulk": "inet", "default": "inet"}
    assert "ip route replace 10.0.0.0/16 dev vti-inet table 110" in br1.runner.calls
    assert [(e["class"], e["from"], e["to"], e["reason"]) for e in entries] == [
        ("voice", "mpls", "inet", "path_down"),
        ("interactive", "mpls", "inet", "path_down"),
    ]
    assert br1.switches["hub", "voice"] == 1 and br1.switches["hub", "bulk"] == 0


def test_a_down_only_round_leaves_a_dead_path_at_once(br1):
    healthy(br1)
    tick(br1, 3)
    fill(br1, "hub", "mpls", [None] * 5)
    br1.fake_clock.t += 0.1
    entries = br1.tick(br1.fake_clock.t, down_only=True)
    assert [(e["class"], e["to"], e["reason"]) for e in entries] == [
        ("voice", "inet", "path_down"),
        ("interactive", "inet", "path_down"),
    ]


def test_a_down_only_round_ignores_a_brownout(br1):
    healthy(br1)
    tick(br1, 3)
    fill(br1, "hub", "mpls", [16.0, None] * 3 + [16.0] * 4)  # lossy but up
    for _ in range(5):
        br1.fake_clock.t += 0.1
        assert br1.tick(br1.fake_clock.t, down_only=True) == []
    assert br1.class_state["hub", "voice"].violations == 0  # only full rounds count violations
    assert br1.reasons["hub", "voice"] == "initial"


def test_a_down_only_round_waits_for_warmup(br1):
    fill(br1, "hub", "mpls", [None] * 5)
    assert br1.tick(br1.fake_clock.t + 1, down_only=True) == []


def test_both_down_deletes_every_class_route(br1):
    healthy(br1)
    tick(br1, 3)
    br1.runner.calls.clear()
    fill(br1, "hub", "mpls", [None] * 5)
    fill(br1, "hub", "inet", [None] * 5)
    tick(br1, 1)
    assert set(classes(br1).values()) == {None}
    assert "ip route del 10.0.0.0/16 table 140" in br1.runner.calls
    assert len([c for c in br1.runner.calls if c.startswith("ip route del")]) == 8
    assert br1.snapshot()["classes"]["hub"]["default"]["reason"] == "path_down:no_path_up"
    assert br1.switches["hub", "default"] == 0  # losing every path isn't a switch between paths


def test_a_route_error_is_retried_next_round(br1):
    healthy(br1)
    tick(br1, 3)
    br1.runner.fail = {"table 110"}
    fill(br1, "hub", "mpls", [None] * 5)
    entries = tick(br1, 1)
    assert br1.class_state["hub", "voice"].current == "mpls"
    assert br1.snapshot()["classes"]["hub"]["voice"]["reason"] == "route_error"
    assert [e["class"] for e in entries] == ["interactive"]
    br1.runner.fail = set()
    entries = tick(br1, 1)
    assert [(e["class"], e["to"]) for e in entries] == [("voice", "inet")]
    assert br1.switches["hub", "voice"] == 1


def test_a_brownout_needs_three_rounds(br1):
    healthy(br1)
    tick(br1, 3)
    fill(br1, "hub", "mpls", [16.0, None] * 3 + [16.0] * 4)  # 3 of 25 lost: 12%, still up
    reasons = []
    for _ in range(3):
        tick(br1, 1)
        reasons.append(br1.reasons["hub", "voice"])
    assert reasons == ["sla_violation_1_of_3", "sla_violation_2_of_3", "sla_violation"]
    assert classes(br1)["bulk"] == "inet"


def test_a_new_policy_follows_the_preempt_rule(br1):
    """W43: voice moves to inet at once because inet has been compliant for 30 s already."""
    healthy(br1)
    tick(br1, 3)
    for _ in range(40):
        tick(br1, 1)
    pushed = INTENT.policy_for("br1")
    pushed["version"] = "ba167990388b"
    pushed["classes"]["voice"]["prefer"] = ["inet", "mpls"]
    assert br1.store.offer(pushed)
    entries = tick(br1, 1)
    assert [(e["class"], e["to"], e["reason"], e["policy"]) for e in entries] == [
        ("voice", "inet", "preempt_preferred", "ba167990388b")
    ]


def test_the_decision_log_line(br1):
    healthy(br1)
    tick(br1, 3)
    fill(br1, "hub", "mpls", [None] * 5)
    tick(br1, 1)
    line = json.loads(br1.lines[4])
    assert {k: line[k] for k in ("ts", "site", "peer", "class", "from", "to", "reason", "policy")} == {
        "ts": 1796723412.25, "site": "br1", "peer": "hub", "class": "voice", "from": "mpls", "to": "inet",
        "reason": "path_down", "policy": "cff62cd70e29",
    }  # fmt: skip
    assert line["stats"]["mpls"] == {
        "up": False,
        "rtt_ms": 16.0,
        "jitter_ms": 0.0,
        "loss_pct": 20.0,
        "samples": 25,
    }


def test_snapshot_is_the_state_document(br1):
    healthy(br1)
    tick(br1, 3)
    s = br1.snapshot()
    assert list(s) == ["site", "time", "transports", "paths", "classes", "ike", "policy"]
    assert s["transports"] == ["inet", "mpls"]
    assert list(s["paths"]["hub"]) == ["mpls", "inet"]
    assert s["paths"]["hub"]["inet"] == {
        "up": True,
        "rtt_ms": 40.0,
        "jitter_ms": 0.0,
        "loss_pct": 0.0,
        "samples": 25,
    }
    assert list(s["classes"]["hub"]) == ["voice", "interactive", "bulk", "default"]
    assert s["ike"] == {
        "hub-mpls": {"ike": "none", "children": {}},
        "hub-inet": {"ike": "none", "children": {}},
    }
    assert s["policy"] == {"version": "cff62cd70e29", "source": "bootstrap", "controller_ok": False}


def test_the_hub_steers_each_branch_separately(tmp_path):
    run, clock = Runner(), Clock()
    hub = Agent(cfg_for("hub", tmp_path), run=run, clock=clock, write_log=lambda line: None)
    hub.fake_clock = clock
    healthy(hub, ("br1", "br2"))
    fill(hub, "br2", "mpls", [None] * 5)
    tick(hub, 3)
    assert classes(hub, "br1")["voice"] == "mpls" and classes(hub, "br2")["voice"] == "inet"
    assert "ip route replace 10.1.0.0/16 dev vti-br1-mpls table 110" in run.calls
    assert "ip route replace 10.2.0.0/16 dev vti-br2-inet table 110" in run.calls


def test_poll_ike(br1):
    text = (REPO / "tests" / "fixtures" / "list-sas-br1.txt").read_text()
    br1.poll_ike(lambda argv, **kw: subprocess.CompletedProcess(argv, 0, text, ""))
    assert br1.snapshot()["ike"]["hub-inet"] == {"ike": "ESTABLISHED", "children": {"hub-inet": "INSTALLED"}}
    br1.poll_ike(lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", "charon not running"))
    assert br1.snapshot()["ike"]["hub-inet"]["ike"] == "ESTABLISHED"  # the last known state stays


def test_metrics_text(br1):
    healthy(br1)
    tick(br1, 3)
    fill(br1, "hub", "mpls", [None] * 5)
    tick(br1, 1)
    text = render_metrics(br1.snapshot())
    for name in METRIC_NAMES:
        assert f"# TYPE {name} " in text
    assert 'sdwan_path_up{site="br1",peer="hub",transport="mpls"} 0' in text
    assert 'sdwan_path_rtt_ms{site="br1",peer="hub",transport="inet"} 40.000' in text
    assert 'sdwan_class_path{site="br1",peer="hub",class="voice",transport="inet"} 1' in text
    assert 'sdwan_class_path{site="br1",peer="hub",class="voice",transport="mpls"} 0' in text
    assert 'sdwan_path_switches_total{site="br1",peer="hub",class="voice"} 1' in text
    assert 'sdwan_ike_sa_up{site="br1",conn="hub-mpls"} 0' in text
    assert 'sdwan_policy_info{site="br1",version="cff62cd70e29",source="bootstrap"} 1' in text
    assert 'sdwan_controller_reachable{site="br1"} 0' in text


def test_metrics_nan_and_label_escaping(br1):
    snap = br1.snapshot()
    snap["site"] = 'b"r\\1'
    text = render_metrics(snap)
    assert 'sdwan_path_rtt_ms{site="b\\"r\\\\1",peer="hub",transport="mpls"} NaN' in text


@pytest.fixture
def server(br1):
    healthy(br1)
    tick(br1, 3)
    srv = serve("127.0.0.1", 0, br1.snapshot)
    yield f"http://127.0.0.1:{srv.server_address[1]}", srv
    srv.shutdown()
    srv.server_close()


def get(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status, r.headers["Content-Type"], r.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, "", ""


def test_http_endpoints(server):
    base, _ = server
    code, ctype, body = get(f"{base}/state")
    assert (code, ctype, json.loads(body)["classes"]["hub"]["voice"]["path"]) == (
        200,
        "application/json",
        "mpls",
    )
    code, ctype, body = get(f"{base}/metrics")
    assert code == 200 and ctype.startswith("text/plain; version=0.0.4") and "sdwan_path_up" in body
    assert get(f"{base}/healthz")[::2] == (200, "ok\n")
    assert get(f"{base}/nope")[0] == 404


def test_a_snapshot_failure_is_a_500():
    srv = serve("127.0.0.1", 0, lambda: 1 / 0)
    try:
        assert get(f"http://127.0.0.1:{srv.server_address[1]}/state")[0] == 500
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("text", [None, "{not json", json.dumps({"site": "br1"})])
def test_a_bad_config_exits_3(tmp_path, text, capsys):
    path = tmp_path / "agent.json"
    if text is not None:
        path.write_text(text)
    assert run_agent(str(path)) == 3
    assert "sdwan agent:" in capsys.readouterr().err


def test_the_decision_log_writer(tmp_path):
    write = agent_main.append_line(str(tmp_path / "log" / "decisions.jsonl"))
    write('{"a": 1}')
    write('{"a": 2}')
    assert (tmp_path / "log" / "decisions.jsonl").read_text() == '{"a": 1}\n{"a": 2}\n'
    agent_main.append_line(str(tmp_path / "log" / "decisions.jsonl" / "x"))(
        "{}"
    )  # a file in the way: logged, not raised


# ---- Policy polling (phase 10) ------------------------------------------------------------
class Controller:
    """A fake fetch: answers from a script and records what the agent sent."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def __call__(self, url, ctx, etag):
        self.sent.append((url, ctx, etag))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def polling_agent(tmp_path, *answers):
    ctl = Controller(*answers)
    a = Agent(
        cfg_for("br1", tmp_path),
        run=Runner(),
        write_log=lambda line: None,
        fetch_policy=ctl,
        tls=lambda *paths: paths,
    )
    return a, ctl


def body(version="ba167990388b", **change):
    p = INTENT.policy_for("br1")
    p["version"] = version
    p["classes"]["voice"]["prefer"] = ["inet", "mpls"]
    p.update(change)
    return json.dumps(p).encode()


def test_a_200_installs_the_policy_and_remembers_the_etag(tmp_path):
    a, ctl = polling_agent(tmp_path, (200, body(), '"ba167990388b"'), (304, b"", '"ba167990388b"'))
    a.poll_controller()
    assert (a.store.version, a.store.source, a.controller_ok, a.etag) == (
        "ba167990388b",
        "controller",
        True,
        '"ba167990388b"',
    )
    a.poll_controller()
    assert ctl.sent[0] == (
        "https://ctl.sdwan.test:8443/v1/policy/br1",
        ("/etc/swanctl/x509ca/sdwan-ca.crt", "/etc/swanctl/x509/br1.crt", "/etc/swanctl/private/br1.key"),
        None,
    )
    assert ctl.sent[1][2] == '"ba167990388b"'
    assert a.store.version == "ba167990388b"


def test_an_unreachable_controller_keeps_the_policy(tmp_path):
    a, _ = polling_agent(tmp_path, (200, body(), '"ba167990388b"'), OSError("timed out"), (304, b"", None))
    a.poll_controller()
    a.poll_controller()
    assert (a.controller_ok, a.store.version) == (False, "ba167990388b")
    a.poll_controller()
    assert a.controller_ok


@pytest.mark.parametrize("bad", [b"{not json", body(site="br2"), body(version="")])
def test_a_bad_policy_is_rejected_but_the_controller_is_up(tmp_path, bad):
    a, _ = polling_agent(tmp_path, (200, bad, '"x"'))
    a.poll_controller()
    assert (a.controller_ok, a.store.version, a.store.rejected, a.etag) == (True, "cff62cd70e29", 1, None)


def test_an_http_error_is_reachable_but_changes_nothing(tmp_path):
    a, _ = polling_agent(tmp_path, (403, b'{"error": "certificate does not match site"}', None))
    a.poll_controller()
    assert (a.controller_ok, a.store.source) == (True, "bootstrap")


def test_a_tls_setup_failure_is_unreachable(tmp_path):
    def tls(*paths):
        raise FileNotFoundError(2, "No such file", paths[1])

    a = Agent(cfg_for("br1", tmp_path), run=Runner(), write_log=lambda line: None, tls=tls)
    a.controller_ok = True
    a.poll_controller()
    assert not a.controller_ok


def test_reachability_is_logged_once_per_change(tmp_path, caplog):
    a, _ = polling_agent(
        tmp_path,
        OSError("no route"),
        OSError("no route"),
        (304, b"", None),
        (304, b"", None),
        OSError("reset"),
    )
    with caplog.at_level("INFO", logger="sdwan.agent"):
        for _ in range(5):
            a.poll_controller()
    msgs = [r.getMessage() for r in caplog.records]
    assert msgs == [
        "controller unreachable, keeping policy cff62cd70e29: no route",
        "controller reachable",
        "controller unreachable, keeping policy cff62cd70e29: reset",
    ]
