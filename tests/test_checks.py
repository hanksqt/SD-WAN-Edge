"""Base checks against a FakeLab, and the parsers they use (phase 5)."""

import re
from pathlib import Path

import pytest
from fakelab import FakeLab

from sdwan.labctl.checks import (
    ike,
    ike_alg_line,
    netem,
    nft_counter_packets,
    overlay,
    ping_avg_ms,
    route_dev,
    rtt_bounds,
    underlay,
    xfrm_policies,
)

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


# ---- IKE and overlay (phase 6) --------------------------------------------------------------

FIXTURES = Path(__file__).resolve().parent / "fixtures"
LIST_SAS = {
    "hub": (FIXTURES / "list-sas-hub.txt").read_text(),
    "br1": (FIXTURES / "list-sas-br1.txt").read_text(),
    "br2": (FIXTURES / "list-sas-br1.txt").read_text(),  # same connection names as br1
}
KEYS = {"hub": [11, 12, 21, 22], "br1": [11, 12], "br2": [21, 22]}
SOCKET_POLICIES = "src 0.0.0.0/0 dst 0.0.0.0/0 \n\tsocket in priority 0 ptype main \nsrc ::/0 dst ::/0 \n\tsocket out priority 0 ptype main \n"


def xfrm_text(keys, unmarked=False) -> str:
    out = ""
    for k in keys:
        for d in ("out", "fwd", "in"):
            mark = "" if unmarked and k == keys[0] else f"\tmark {k:#x}/0xffffffff \n"
            out += f"src 0.0.0.0/0 dst 0.0.0.0/0 \n\tdir {d} priority 399999 ptype main \n{mark}\ttmpl src a dst b\n"
    return out + SOCKET_POLICIES


def ike_healthy(node, cmd):
    if cmd == "swanctl --list-sas --noblock":
        return 0, LIST_SAS[node], ""
    if cmd == "ip xfrm policy":
        return 0, xfrm_text(KEYS[node]), ""
    raise AssertionError(cmd)


def overlay_healthy(node, cmd):
    if cmd.startswith("ping") or cmd == "true":
        return 0, "", ""
    if cmd.startswith("curl"):
        return 0, "dc-srv\n", ""
    if cmd == "nft list counter inet sdwan leak":
        return 0, "table inet sdwan {\n\tcounter leak {\n\t\tpackets 0 bytes 0\n\t}\n}\n", ""
    raise AssertionError(cmd)


def s04_captures(mix=False):
    """isp-a (mpls) sees ESP, isp-b (inet) sees UDP 4500; `mix` puts ESP on isp-b eth2."""

    def count(node, iface, filt):
        if node == "isp-a":
            return 5 if filt == "ip proto 50" else 0
        if mix and iface == "eth2" and filt == "ip proto 50":
            return 2
        return 5 if filt == "udp port 4500" else 0

    return count


class CaptureLab(FakeLab):
    def __init__(self, responder, count):
        super().__init__(responder)
        self.count = count

    def capture(self, node, iface, filt, seconds, while_=None):
        self.calls.append(("capture", node, iface, filt, while_))
        return self.count(node, iface, filt)


def test_xfrm_policies():
    pols = xfrm_policies(xfrm_text([11]))
    assert [p["dir"] for p in pols] == ["out", "fwd", "in", None, None]
    assert [p["mark"] for p in pols] == [11, 11, 11, None, None]
    assert pols[-1]["sel"] == "::/0 ::/0"


def test_nft_counter_packets():
    assert nft_counter_packets("counter leak {\n packets 12 bytes 840\n}") == 12
    assert nft_counter_packets("Error: No such file or directory") is None


def test_ike_alg_line():
    assert ike_alg_line("aes256gcm16-prfsha384-ecp384") == "AES_GCM_16-256/PRF_HMAC_SHA2_384/ECP_384"


def test_ike_healthy():
    results = ike(FakeLab(ike_healthy))
    assert [r.ok for r in results] == [True] * 5, results


def test_ike_tunnel_down():
    def respond(node, cmd):
        if node == "hub" and cmd.startswith("swanctl"):
            return 0, LIST_SAS["hub"].replace("br2-inet: #3, ESTABLISHED", "br2-inet: #3, CONNECTING"), ""
        return ike_healthy(node, cmd)

    results = ike(FakeLab(respond))
    assert not results[0].ok and results[0].detail == "down: br2-inet"
    assert all(r.ok for r in results[1:3])


def test_ike_charon_not_running():
    def respond(node, cmd):
        if node == "br2" and cmd.startswith("swanctl"):
            return 1, "", "connecting to 'unix:///var/run/charon.vici' failed: No such file or directory"
        return ike_healthy(node, cmd)

    results = ike(FakeLab(respond))
    assert not results[2].ok and "charon.vici" in results[2].detail
    assert not results[3].ok and results[3].detail == "br2: 0 of 0 IKE_SAs"


def test_ike_wrong_algorithm():
    def respond(node, cmd):
        if node == "br1" and cmd.startswith("swanctl"):
            return (
                0,
                LIST_SAS["br1"].replace(
                    "AES_GCM_16-256/PRF_HMAC_SHA2_384/ECP_384", "AES_GCM_16-128/PRF_HMAC_SHA2_256/ECP_256", 1
                ),
                "",
            )
        return ike_healthy(node, cmd)

    assert ike(FakeLab(respond))[3].detail == "br1: 1 of 2 IKE_SAs"


def test_ike_unmarked_policy():
    def respond(node, cmd):
        if node == "br2" and cmd == "ip xfrm policy":
            return 0, xfrm_text(KEYS["br2"], unmarked=True), ""
        return ike_healthy(node, cmd)

    r = ike(FakeLab(respond))[4]
    assert not r.ok and "br2: unmarked 0.0.0.0/0 policy" in r.detail


def test_overlay_healthy():
    lab = CaptureLab(overlay_healthy, s04_captures())
    results = overlay(lab)
    assert [r.ok for r in results] == [True] * 5, results
    pings = [c[1] for c in lab.calls if c[0] == "br1"]
    assert "ping -c 2 -W 1 10.255.11.1" in pings and "ping -c 2 -W 1 10.255.12.1" in pings
    host_pings = [c[1] for c in lab.calls if c[0] == "br1-host"]
    assert "ping -c 2 -W 1 10.0.10.10" in host_pings and "ping -c 2 -W 1 10.2.10.10" in host_pings


def test_overlay_encap_on_the_wrong_transport():
    r = overlay(CaptureLab(overlay_healthy, s04_captures(mix=True)))[3]
    assert not r.ok and r.detail == "isp-b eth2: udp port 4500 5, ip proto 50 2"


def test_overlay_leak_counter():
    def respond(node, cmd):
        if node == "br2" and cmd.startswith("nft"):
            return 0, "counter leak { packets 4 bytes 336 }", ""
        return overlay_healthy(node, cmd)

    r = overlay(CaptureLab(respond, s04_captures()))[4]
    assert not r.ok and r.detail == "br2: 4"


def test_overlay_curl_wrong_page():
    def respond(node, cmd):
        if cmd.startswith("curl"):
            return 0, "<html>nginx</html>", ""
        return overlay_healthy(node, cmd)

    r = overlay(CaptureLab(respond, s04_captures()))[2]
    assert not r.ok
