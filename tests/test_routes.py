"""RouteProgrammer: the exact ip commands, and which failures count (W32)."""

import subprocess

import pytest

from sdwan.agent.routes import RouteError, RouteProgrammer


class Runner:
    def __init__(self, rc=0, stderr=""):
        self.calls, self.rc, self.stderr = [], rc, stderr

    def __call__(self, argv):
        self.calls.append(" ".join(argv))
        return subprocess.CompletedProcess(argv, self.rc, "", self.stderr)


def test_replace_every_prefix():
    run = Runner()
    RouteProgrammer(run).apply(110, ["10.0.0.0/16", "10.2.0.0/16"], "vti-inet")
    assert run.calls == [
        "ip route replace 10.0.0.0/16 dev vti-inet table 110",
        "ip route replace 10.2.0.0/16 dev vti-inet table 110",
    ]


def test_delete_when_no_path():
    run = Runner()
    RouteProgrammer(run).apply(140, ["10.0.0.0/16"], None)
    assert run.calls == ["ip route del 10.0.0.0/16 table 140"]


def test_deleting_a_missing_route_is_fine():
    RouteProgrammer(Runner(2, "RTNETLINK answers: No such process\n")).apply(140, ["10.0.0.0/16"], None)


@pytest.mark.parametrize(
    ("dev", "stderr"),
    [
        ("vti-inet", 'Cannot find device "vti-inet"'),
        (None, "RTNETLINK answers: Operation not permitted"),
        ("vti-mpls", "No such process"),
    ],
)
def test_other_failures_raise(dev, stderr):
    with pytest.raises(RouteError, match=stderr.split(":")[-1].strip().strip('"')):
        RouteProgrammer(Runner(2, stderr)).apply(110, ["10.0.0.0/16"], dev)


def test_a_hung_ip_command_raises():
    def run(argv):
        raise subprocess.TimeoutExpired(argv, 5)

    with pytest.raises(RouteError, match="timed out"):
        RouteProgrammer(run).apply(110, ["10.0.0.0/16"], "vti-mpls")
