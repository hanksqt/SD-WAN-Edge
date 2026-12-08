"""The CLI surface from PROJECT_SPEC.md section 3.3: every command answers --help,
arguments parse with the documented defaults, and unbuilt commands exit 2."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from sdwan.cli import build_parser, main

REPO = Path(__file__).resolve().parent.parent
INTENT = str(REPO / "intents" / "intent.yaml")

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


def _id(cmd: list[str]) -> str:
    return " ".join(cmd) or "sdwan"


@pytest.mark.parametrize("cmd", COMMANDS, ids=_id)
def test_help_exits_0(cmd, capsys):
    with pytest.raises(SystemExit) as exc:
        main([*cmd, "--help"])
    assert exc.value.code == 0
    assert "usage: sdwan" in capsys.readouterr().out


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
    built = [
        ["lab", "wait"],
        ["lab", "check", "underlay"],
        ["lab", "state", "br1"],
        ["lab", "impair", "br1", "mpls", "blackout"],
        ["lab", "qos", "on"],
        ["lab", "push-intent", "intents/intent.yaml"],
        ["lab", "scenarios"],
    ]
    for argv in built:
        assert p.parse_args([*argv, "--intent", "x.yaml"]).intent == "x.yaml"


def test_python_m_sdwan():
    r = subprocess.run([sys.executable, "-m", "sdwan", "--help"], capture_output=True, text=True, check=False)
    assert r.returncode == 0
    assert "usage: sdwan" in r.stdout


# ---- lint, render, policy ----------------------------------------------------------
def test_lint_ok(capsys):
    assert main(["lint", "--intent", INTENT]) == 0
    assert "ok, 3 sites, 4 tunnels, policy cff62cd70e29" in capsys.readouterr().out


def test_lint_broken_demo_exits_3(capsys):
    assert main(["lint", "--intent", str(REPO / "intents/demos/broken.yaml")]) == 3
    assert "app_classes: marks must be unique" in capsys.readouterr().err


def test_lint_prints_every_problem(tmp_path, capsys):
    bad = tmp_path / "bad.yaml"
    text = Path(INTENT).read_text().replace("version: 1", "version: 2").replace("mark: 0x200", "mark: 0x100")
    bad.write_text(text)
    assert main(["lint", "--intent", str(bad)]) == 3
    err = capsys.readouterr().err.splitlines()
    assert err == [f"{bad}: version: must be 1", f"{bad}: app_classes: marks must be unique"]


def test_lint_missing_file_exits_3(tmp_path, capsys):
    assert main(["lint", "--intent", str(tmp_path / "none.yaml")]) == 3
    assert "can't read" in capsys.readouterr().err


def test_render(tmp_path, capsys):
    assert main(["render", "--intent", INTENT, "-o", str(tmp_path)]) == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["br1", "br2", "hub"]
    assert "rendered 15 files" in capsys.readouterr().out


def test_render_refuses_a_broken_intent(tmp_path):
    assert main(["render", "--intent", str(REPO / "intents/demos/broken.yaml"), "-o", str(tmp_path)]) == 3
    assert list(tmp_path.iterdir()) == []


def test_render_unwritable_output_exits_2(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("")
    assert main(["render", "--intent", INTENT, "-o", str(blocker)]) == 2


def test_policy(capsys):
    assert main(["policy", "--intent", INTENT]) == 0
    p = json.loads(capsys.readouterr().out)
    assert p["version"] == "cff62cd70e29" and "site" not in p
    assert main(["policy", "--intent", INTENT, "--site", "br1"]) == 0
    assert json.loads(capsys.readouterr().out)["site"] == "br1"


def test_policy_unknown_site_exits_3(capsys):
    assert main(["policy", "--intent", INTENT, "--site", "br9"]) == 3
    assert "unknown site br9" in capsys.readouterr().err


@pytest.mark.parametrize("listen", ["8443", "0.0.0.0:", "0.0.0.0:99999", "host:http"])
def test_controller_bad_listen_exits_3(listen, capsys):
    argv = ["controller", "--intent", "i.yaml", "--ca", "ca", "--cert", "c", "--key", "k", "--listen", listen]
    assert main(argv) == 3
    assert "--listen must be HOST:PORT" in capsys.readouterr().err


def test_controller_missing_cert_exits_2(tmp_path, capsys):
    argv = [
        "controller",
        "--intent",
        "intents/intent.yaml",
        "--ca",
        str(tmp_path / "ca"),
        "--cert",
        str(tmp_path / "c"),
        "--key",
        str(tmp_path / "k"),
        "--listen",
        "127.0.0.1:8443",
    ]
    assert main(argv) == 2
    assert "sdwan controller:" in capsys.readouterr().err
