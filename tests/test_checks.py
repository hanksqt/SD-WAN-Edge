"""Base checks against a FakeLab, and the parsers they use (phase 5)."""

import re

import pytest
from fakelab import FakeLab

from sdwan.labctl.checks import netem, ping_avg_ms, route_dev, rtt_bounds, underlay

HUB_WAN = {"198.51.100.2": "eth2", "203.0.113.2": "eth3"}
NETEM = {"isp-a": "delay 4ms  1ms", "isp-b": "delay 10ms  3ms"}
RTT = {"198.51.100.2": 17.0, "203.0.113.2": 42.0}


def healthy(node: str, cmd: str) -> tuple[int, str, str]:
    """What a correct phase 5 lab answers."""
    if cmd.startswith("test -f /tmp/ready"):
        return 0, "", ""
    if cmd == "ip route show default":
        if node.endswith("-host"):
            return 0, f"default via 10.{node[2]}.10.1 dev eth1.10 \n", ""
        if node in ("dc-srv", "ctl"):
            return 0, "default via 10.0.10.1 dev eth1 \n", ""
        return 0, "", ""
    if m := re.fullmatch(r"ping -c \d+ -i 0\.2 -W 1 (\S+)", cmd):
        avg = RTT[m.group(1)]
        return 0, f"10 packets transmitted, 10 received\nrtt min/avg/max/mdev = 15.0/{avg}/19.0/1.0 ms\n", ""
    if m := re.fullmatch(r"ip route get (\S+)", cmd):
        return 0, f"{m.group(1)} via x dev {HUB_WAN[m.group(1)]} src y uid 0\n", ""
    if re.fullmatch(r"ping -c 2 -W 1 \S+", cmd):
        return 0, "", ""
    if m := re.fullmatch(r"ip route get 10\.0\.10\.10 from (\S+)", cmd):
        return 0, f"10.0.10.10 from {m.group(1)} via 10.1.20.1 dev eth1.20 table 20 uid 0\n", ""
    if m := re.fullmatch(r"tc qdisc show dev (\S+)", cmd):
        return 0, f"qdisc netem 8001: root refcnt 2 limit 10000 {NETEM[node]}\n", ""
    raise AssertionError(f"unexpected command on {node}: {cmd}")


def override(**answers):
    """`healthy`, except (node, cmd) pairs in `answers` (keys 'node|cmd')."""
    table = {tuple(k.split("|", 1)): v for k, v in answers.items()}

    def respond(node, cmd):
        return table.get((node, cmd)) or healthy(node, cmd)

    return respond


# ---- Parsers ---------------------------------------------------------------------------
def test_ping_avg():
    assert ping_avg_ms("rtt min/avg/max/mdev = 15.982/17.104/19.311/1.002 ms") == 17.104
    assert ping_avg_ms("3 packets transmitted, 0 received, 100% packet loss") is None


def test_route_dev():
    assert route_dev("203.0.113.2 via 203.0.113.5 dev eth3 src 203.0.113.6 uid 0") == "eth3"
    assert route_dev("RTNETLINK answers: Network is unreachable") is None


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("qdisc netem 8004: root refcnt 2 limit 10000 delay 4ms  1ms", (4.0, 1.0, 0.0)),
        ("qdisc netem 8004: root refcnt 2 limit 10000 delay 44ms  10ms loss 10%", (44.0, 10.0, 10.0)),
        ("qdisc netem 8004: root refcnt 2 limit 10000 delay 160ms", (160.0, 0.0, 0.0)),
        ("qdisc netem 8004: root refcnt 2 limit 10000 delay 4ms  1ms loss 100%", (4.0, 1.0, 100.0)),
        ("qdisc netem 1: root refcnt 2 limit 1000 delay 500us", (0.5, 0.0, 0.0)),
    ],
)
def test_netem(line, expected):
    assert netem(line) == expected


def test_netem_absent():
    assert netem("qdisc noqueue 0: root refcnt 2") is None


def test_rtt_bounds():
    assert rtt_bounds(16) == (12, 24)
    assert rtt_bounds(40) == (30, 50)


# ---- Underlay ----------------------------------------------------------------------------
def test_underlay_healthy():
    lab = FakeLab(healthy)
    results = underlay(lab)
    assert len(results) == 9
    assert all(r.ok for r in results), [r for r in results if not r.ok]
    assert "br1 17.0 ms, br2 17.0 ms" in results[2].detail
    # the fail-closed capture runs on every branch-facing ISP port while the host pings dc-srv
    captures = [c for c in lab.calls if c[0] == "capture"]
    assert {(c[1], c[2]) for c in captures} == {
        ("isp-a", "eth2"),
        ("isp-a", "eth3"),
        ("isp-b", "eth2"),
        ("isp-b", "eth3"),
    }
    assert all(c[3] == "net 10.0.0.0/8" and c[4][1] == "ping -c 3 -W 1 10.0.10.10" for c in captures)


def _failed(lab) -> list[str]:
    return [r.name for r in underlay(lab) if not r.ok]


def test_a_node_that_is_not_ready():
    lab = FakeLab(override(**{"ctl|test -f /tmp/ready": (1, "", "")}))
    results = underlay(lab)
    assert not results[0].ok and results[0].detail == "not ready: ctl"


def test_an_edge_with_a_default_route():
    lab = FakeLab(override(**{"br1|ip route show default": (0, "default via 172.20.24.1 dev eth0\n", "")}))
    assert _failed(lab) == ["no default route on edges and ISPs, none via eth0 anywhere"]


def test_a_host_with_a_management_default_route():
    lab = FakeLab(override(**{"dc-srv|ip route show default": (0, "default via 172.20.24.1 dev eth0\n", "")}))
    assert _failed(lab) == ["no default route on edges and ISPs, none via eth0 anywhere"]


def test_rtt_out_of_range():
    slow = (0, "rtt min/avg/max/mdev = 60.0/61.0/62.0/1.0 ms\n", "")
    lab = FakeLab(override(**{"br2|ping -c 10 -i 0.2 -W 1 198.51.100.2": slow}))
    results = underlay(lab)
    assert not results[2].ok and results[2].detail == "br2: 61.0 ms"


def test_no_reply():
    lab = FakeLab(override(**{"br1|ping -c 10 -i 0.2 -W 1 203.0.113.2": (1, "100% packet loss\n", "")}))
    results = underlay(lab)
    assert not results[3].ok and results[3].detail == "br1: no reply"


def test_transports_mixing():
    lab = FakeLab(override(**{"br1|ip route get 203.0.113.2": (0, "203.0.113.2 via x dev eth2 src y\n", "")}))
    assert _failed(lab) == ["transports don't mix: each hub WAN address routes out of its own WAN"]


def test_voice_leaving_on_the_data_vlan():
    answer = (0, "10.0.10.10 from 10.1.20.10 via 10.1.10.1 dev eth1.10 uid 0\n", "")
    lab = FakeLab(override(**{"br1-host|ip route get 10.0.10.10 from 10.1.20.10": answer}))
    assert _failed(lab) == ["traffic from the phone's address leaves on the voice VLAN (W29)"]


def test_netem_missing_on_one_direction():
    lab = FakeLab(override(**{"isp-b|tc qdisc show dev ifb-eth3": (0, "qdisc noqueue 0: root\n", "")}))
    results = underlay(lab)
    assert not results[7].ok and results[7].detail.startswith("isp-b ifb-eth3: None")


def test_clear_text_leak():
    lab = FakeLab(healthy, captures={("isp-b", "eth3"): 3})
    results = underlay(lab)
    assert not results[8].ok and results[8].detail == "isp-b eth3: 3 clear-text packets"
