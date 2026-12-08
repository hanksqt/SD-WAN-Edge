"""The lab driver, the Docker wrapper and the lab CLI, all without Docker (phase 5)."""

import argparse
import subprocess

import pytest
from fakelab import INTENT, REPO, TOPOLOGY, FakeLab

from sdwan.cli import CHECKS as CLI_CHECKS
from sdwan.cli import main
from sdwan.labctl import cli as labcli
from sdwan.labctl import docker
from sdwan.labctl.lab import Lab, LabError, wait_ready


# ---- Lab ---------------------------------------------------------------------------------
def test_roles_come_from_the_intent_and_topology():
    lab = Lab(INTENT, TOPOLOGY)
    assert lab.nodes == ["hub", "br1", "br2", "isp-a", "isp-b", "br1-host", "br2-host", "dc-srv", "ctl"]
    assert lab.mgmt["br1"] == "172.20.24.21" and lab.mgmt["isp-b"] == "172.20.24.42"
    assert lab.edges == ["hub", "br1", "br2"]
    assert lab.isps == ["isp-a", "isp-b"]
    assert (lab.host_of("br2"), lab.host_vlan_if("br2", "voice")) == ("br2-host", "eth1.20")


def test_from_files_rejects_a_file_that_is_not_a_topology(tmp_path):
    bad = tmp_path / "t.yml"
    bad.write_text("name: x\n")
    with pytest.raises(ValueError, match="topology.nodes"):
        Lab.from_files(REPO / "intents/intent.yaml", bad)


def test_capture_counts_lines():
    lab = Lab(INTENT, TOPOLOGY, exec_=lambda node, cmd, timeout=30: (0, "7\n", ""))
    assert lab.capture("isp-a", "eth2", "ip proto 50", 1) == 7


def test_capture_that_did_not_run():
    lab = Lab(INTENT, TOPOLOGY, exec_=lambda node, cmd, timeout=30: (1, "", "tcpdump: eth9: No such device"))
    with pytest.raises(LabError, match="No such device"):
        lab.capture("isp-a", "eth9", "icmp", 1)


def test_capture_quotes_the_filter():
    seen = []
    lab = Lab(INTENT, TOPOLOGY, exec_=lambda node, cmd, timeout=30: seen.append(cmd) or (0, "0\n", ""))
    lab.capture("isp-a", "eth2", "ip proto 50 and ip[1] & 0xfc == 0xb8", 2)
    assert seen == [
        "timeout 2 tcpdump -nni eth2 -l 'ip proto 50 and ip[1] & 0xfc == 0xb8' 2>/dev/null | grep -c ."
    ]


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_wait_ready_all_at_once():
    assert wait_ready(FakeLab(lambda n, c: (0, "", "")), 10) == []


def test_wait_ready_after_a_while():
    clock = Clock()
    lab = FakeLab(lambda n, c: (0 if clock.t >= 3 or n != "ctl" else 1, "", ""))
    assert wait_ready(lab, 10, clock=clock, sleep=clock.sleep) == []
    assert clock.t == 3


def test_wait_ready_times_out_naming_the_nodes():
    clock = Clock()
    lab = FakeLab(lambda n, c: (1 if n in ("dc-srv", "br2") else 0, "", ""))
    assert wait_ready(lab, 5, clock=clock, sleep=clock.sleep) == ["br2", "dc-srv"]
    assert clock.t == 5


# ---- docker.py -------------------------------------------------------------------------------
def test_node_exec_argv(monkeypatch):
    seen = {}

    def run(argv, **kw):
        seen.update(argv=argv, **kw)
        return subprocess.CompletedProcess(argv, 0, "out", "err")

    monkeypatch.setattr(subprocess, "run", run)
    assert docker.node_exec("br1", "ip -br a", timeout=5) == (0, "out", "err")
    assert seen["argv"] == ["docker", "exec", "clab-sdwan-br1", "bash", "-lc", "ip -br a"]
    assert seen["timeout"] == 5


def test_node_exec_timeout(monkeypatch):
    def run(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"], output=b"partial")

    monkeypatch.setattr(subprocess, "run", run)
    rc, out, err = docker.node_exec("br1", "sleep 99", timeout=1)
    assert (rc, out) == (124, "partial") and "timed out" in err


def test_docker_missing(monkeypatch):
    def run(argv, **kw):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(docker.DockerError, match="not installed"):
        docker.running()


def test_running_strips_the_prefix(monkeypatch):
    out = "clab-sdwan-hub\nclab-spike-br1\nclab-sdwan-br1-host\nsdwan-grafana\n"
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 0, out, ""))
    assert docker.running() == {"hub", "br1-host"}


def test_exec_bg_failure(monkeypatch):
    monkeypatch.setattr(
        subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", "No such container")
    )
    with pytest.raises(docker.DockerError, match="No such container"):
        docker.node_exec_bg("br1", "true")


# ---- sdwan lab wait / check -------------------------------------------------------------------
@pytest.fixture
def use_lab(monkeypatch):
    def install(lab):
        monkeypatch.setattr(labcli.Lab, "from_files", classmethod(lambda cls, *a: lab))

    return install


def test_lab_wait_ok(use_lab, capsys):
    use_lab(FakeLab(lambda n, c: (0, "", "")))
    assert main(["lab", "wait", "--timeout", "1"]) == 0
    assert "all 9 nodes ready" in capsys.readouterr().out


def test_lab_wait_not_deployed(use_lab, capsys):
    use_lab(FakeLab(lambda n, c: (0, "", ""), running=set()))
    assert main(["lab", "wait"]) == 2
    assert "not deployed" in capsys.readouterr().err


def test_lab_wait_docker_missing(use_lab, capsys):
    lab = FakeLab(lambda n, c: (0, "", ""))
    lab._running = lambda: (_ for _ in ()).throw(docker.DockerError("docker is not installed or not on PATH"))
    use_lab(lab)
    assert main(["lab", "wait"]) == 2
    assert "not installed" in capsys.readouterr().err


def test_lab_check_underlay_fails_with_1(use_lab, capsys):
    from test_checks import override

    use_lab(FakeLab(override(**{"br1|ip route show default": (0, "default via 1.2.3.4 dev eth0\n", "")})))
    assert main(["lab", "check", "underlay"]) == 1
    out = capsys.readouterr().out
    assert out.count("PASS  ") == 8 and "FAIL  no default route" in out


def test_lab_check_underlay_passes(use_lab, capsys):
    from test_checks import healthy

    use_lab(FakeLab(healthy))
    assert main(["lab", "check", "underlay"]) == 0
    assert capsys.readouterr().out.count("PASS  ") == 9


def test_every_cli_check_is_built():
    assert list(labcli.CHECKS) == CLI_CHECKS


def test_lab_check_unknown_is_not_implemented(capsys):
    assert labcli.cmd_check(argparse.Namespace(check="routing")) == 2
    assert "not implemented" in capsys.readouterr().err


def test_lab_bad_intent_exits_3(capsys):
    assert main(["lab", "wait", "--intent", str(REPO / "intents/demos/broken.yaml")]) == 3
    assert "marks must be unique" in capsys.readouterr().err
