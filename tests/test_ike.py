"""The swanctl --list-sas parser, against real captures from phase 6."""

import subprocess
from pathlib import Path

import pytest

from sdwan.agent.ike import LIST_SAS, list_sas, parse_list_sas, tunnel_up

FIXTURES = Path(__file__).resolve().parent / "fixtures"
HUB = (FIXTURES / "list-sas-hub.txt").read_text()
BR1 = (FIXTURES / "list-sas-br1.txt").read_text()


def test_hub_has_four_established_tunnels():
    sas = parse_list_sas(HUB)
    assert sorted(sas) == ["br1-inet", "br1-mpls", "br2-inet", "br2-mpls"]
    for conn, sa in sas.items():
        assert sa == {"ike": "ESTABLISHED", "children": {conn: "INSTALLED"}}
        assert tunnel_up(sas, conn)


def test_branch_has_two():
    sas = parse_list_sas(BR1)
    assert sorted(sas) == ["hub-inet", "hub-mpls"]
    assert all(tunnel_up(sas, c) for c in sas)


def test_udp_encapsulated_child_is_parsed():
    assert "TUNNEL-in-UDP" in BR1  # what 5.9.13 prints for encap = yes
    assert parse_list_sas(BR1)["hub-inet"]["children"] == {"hub-inet": "INSTALLED"}


def test_installed_child_under_a_rekeying_ike_sa_still_counts():
    text = BR1.replace("hub-mpls: #1, ESTABLISHED, IKEv2", "hub-mpls: #1, REKEYING, IKEv2")
    sas = parse_list_sas(text)
    assert sas["hub-mpls"] == {"ike": "REKEYING", "children": {"hub-mpls": "INSTALLED"}}
    assert not tunnel_up(sas, "hub-mpls")  # tunnel_up wants an ESTABLISHED IKE_SA
    assert sas["hub-inet"]["ike"] == "ESTABLISHED"


def test_established_wins_during_a_reauth():
    old = "hub-mpls: #7, DELETING, IKEv2, 1111111111111111_i* 2222222222222222_r\n"
    for text in (old + BR1, BR1 + old):
        assert parse_list_sas(text)["hub-mpls"]["ike"] == "ESTABLISHED"


def test_installed_wins_during_a_child_rekey():
    child = "  hub-mpls: #9, reqid 1, REKEYED, TUNNEL, ESP:AES_GCM_16-256\n"
    i = BR1.index("hub-mpls: #1, ESTABLISHED")
    j = BR1.index("\n", i) + 1
    for text in (BR1[:j] + child + BR1[j:], BR1 + child):
        assert parse_list_sas(text)["hub-mpls"]["children"]["hub-mpls"] == "INSTALLED"


def test_a_tunnel_that_is_connecting():
    text = "hub-mpls: #3, CONNECTING, IKEv2, 4b1f000000000000_i* 0000000000000000_r\n  local  'br1.sdwan.test' @ 198.51.100.6[500]\n"
    sas = parse_list_sas(text)
    assert sas == {"hub-mpls": {"ike": "CONNECTING", "children": {}}}
    assert not tunnel_up(sas, "hub-mpls")
    assert not tunnel_up(sas, "hub-inet")


def test_nothing_and_noise():
    assert parse_list_sas("") == {}
    assert parse_list_sas("plugin 'ldap': failed to load - ldap_plugin_create not found\n") == {}


def test_list_sas_runs_swanctl_noblock():
    seen = {}

    def run(argv, **kw):
        seen.update(argv=argv, **kw)
        return subprocess.CompletedProcess(argv, 0, BR1, "plugin 'ldap': failed to load")

    assert sorted(list_sas(run)) == ["hub-inet", "hub-mpls"]
    assert seen["argv"] == LIST_SAS == ["swanctl", "--list-sas", "--noblock"]
    assert seen["timeout"] == 5


def test_list_sas_failure():
    def run(argv, **kw):
        return subprocess.CompletedProcess(argv, 1, "", "connecting to 'unix:///var/run/charon.vici' failed")

    with pytest.raises(OSError, match="charon.vici"):
        list_sas(run)
