"""The CLI surface from PROJECT_SPEC.md section 3.3: every command answers --help,
arguments parse with the documented defaults, and unbuilt commands exit 2."""

import subprocess
import sys

import pytest

from sdwan.cli import build_parser, main

COMMANDS = [
    [],
    ["lint"],
    ["render"],
    ["policy"],
    ["agent"],
    ["controller"],
    ["voip"],
    ["voip", "send"],
    ["voip", "recv"],
    ["probe"],
    ["probe", "once"],
    ["lab"],
    ["lab", "wait"],
    ["lab", "check"],
    ["lab", "state"],
    ["lab", "impair"],
    ["lab", "qos"],
    ["lab", "push-intent"],
    ["lab", "scenarios"],
]

# One valid invocation per command that isn't built yet. Each phase removes the
# commands it implements from this list.
NOT_BUILT = [
    ["lint"],
    ["render"],
    ["policy"],
    ["agent", "--config", "agent.json"],
    ["controller", "--intent", "i.yaml", "--ca", "ca", "--cert", "c", "--key", "k"],
    ["voip", "send", "--dst", "10.0.10.10", "--stream", "1"],
    ["voip", "recv"],
    ["probe", "once", "--src", "10.255.11.2", "--dst", "10.255.11.1"],
    ["lab", "wait"],
    ["lab", "check", "underlay"],
    ["lab", "state", "br1"],
    ["lab", "impair", "br1", "mpls", "blackout"],
    ["lab", "qos", "on"],
    ["lab", "push-intent", "intents/intent.yaml"],
    ["lab", "scenarios"],
]


def _id(cmd: list[str]) -> str:
    return " ".join(cmd) or "sdwan"


@pytest.mark.parametrize("cmd", COMMANDS, ids=_id)
def test_help_exits_0(cmd, capsys):
    with pytest.raises(SystemExit) as exc:
        main([*cmd, "--help"])
    assert exc.value.code == 0
    assert "usage: sdwan" in capsys.readouterr().out


@pytest.mark.parametrize("cmd", NOT_BUILT, ids=_id)
def test_not_built_exits_2(cmd, capsys):
    assert main(cmd) == 2
    assert f"sdwan {cmd[0]}" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        [],  # no command
        ["voip"],  # no sub-command
        ["lab", "check", "routing"],  # not a check
        ["lab", "impair", "br1", "mpls", "melted"],  # not a profile
        ["lab", "qos", "maybe"],
        ["lab", "scenarios", "--group", "fast"],
        ["agent"],  # --config is required
        ["controller", "--intent", "i.yaml"],  # --ca, --cert, --key are required
        ["voip", "send", "--dst", "10.0.10.10", "--stream", "five"],  # not an int
    ],
    ids=_id,
)
def test_usage_errors_exit_2(argv, capsys):
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 2
    assert "usage: sdwan" in capsys.readouterr().err


def test_defaults():
    p = build_parser()
    a = p.parse_args(["render"])
    assert (a.intent, a.output) == ("intents/intent.yaml", "build")
    a = p.parse_args(["controller", "--intent", "i", "--ca", "a", "--cert", "c", "--key", "k"])
    assert (a.crl, a.listen) == (None, "0.0.0.0:8443")
    a = p.parse_args(["voip", "send", "--dst", "10.0.10.10", "--stream", "7"])
    assert (a.stream, a.port, a.src, a.pps, a.size, a.duration) == (7, 5004, None, 50, 172, 30)
    a = p.parse_args(["voip", "recv"])
    assert (a.port, a.metrics_port) == (5004, 9102)
    a = p.parse_args(["probe", "once", "--src", "s", "--dst", "d"])
    assert (a.port, a.tunnel, a.count) == (4790, 0, 5)
    a = p.parse_args(["lab", "wait"])
    assert (a.timeout, a.intent) == (300, "intents/intent.yaml")
    a = p.parse_args(["lab", "qos", "fifo"])
    assert (a.mode, a.sites) == ("fifo", "hub,br1,br2")
    a = p.parse_args(["lab", "scenarios", "--only", "S01,S07"])
    assert (a.group, a.only, a.report) == ("core", "S01,S07", "reports/scenarios.md")


def test_every_lab_command_takes_intent():
    p = build_parser()
    for argv in [c for c in NOT_BUILT if c[0] == "lab"]:
        assert p.parse_args([*argv, "--intent", "x.yaml"]).intent == "x.yaml"


def test_python_m_sdwan():
    r = subprocess.run([sys.executable, "-m", "sdwan", "--help"], capture_output=True, text=True, check=False)
    assert r.returncode == 0
    assert "usage: sdwan" in r.stdout
