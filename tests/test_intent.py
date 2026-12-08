"""Intent load, every lint rule, derived numbers and the policy version (phase 4)."""

import copy
from pathlib import Path

import pytest
import yaml

from sdwan.intent import MARK_MASK, IntentError, lint, load, loads, tunnel_key

REPO = Path(__file__).resolve().parent.parent
INTENT = REPO / "intents" / "intent.yaml"
RAW = yaml.safe_load(INTENT.read_text())


@pytest.fixture
def it():
    return load(INTENT)


def problems(mutate) -> list[str]:
    d = copy.deepcopy(RAW)
    mutate(d)
    return lint(d)


# ---- The default intent ------------------------------------------------------------
def test_default_intent_is_clean():
    assert lint(copy.deepcopy(RAW)) == []


def test_default_intent_derives_the_lab(it):
    assert (it.hub, it.branches, it.sites) == ("hub", ["br1", "br2"], ["hub", "br1", "br2"])
    assert it.transports == ["mpls", "inet"]
    assert it.classes == ["voice", "interactive", "bulk", "default"]
    tunnels = it.tunnels("hub")
    assert [(t.peer, t.transport, t.key) for t in tunnels] == [
        ("br1", "mpls", 11),
        ("br1", "inet", 12),
        ("br2", "mpls", 21),
        ("br2", "inet", 22),
    ]
    assert [str(it.tunnel_net(t.peer, t.transport)) for t in tunnels] == [
        "10.255.11.0/30",
        "10.255.12.0/30",
        "10.255.21.0/30",
        "10.255.22.0/30",
    ]


def test_branch_view_of_its_tunnels(it):
    mpls, inet = it.tunnels("br1")
    assert (mpls.dev, mpls.ike, mpls.local, mpls.remote) == (
        "vti-mpls",
        "hub-mpls",
        "10.255.11.2",
        "10.255.11.1",
    )
    assert (mpls.local_wan, mpls.remote_wan, mpls.encap) == ("198.51.100.6", "198.51.100.2", "esp")
    assert (inet.dev, inet.ike, inet.key, inet.encap) == ("vti-inet", "hub-inet", 12, "udp")
    assert inet.peer_identity == "hub.sdwan.test"


def test_hub_view_of_its_tunnels(it):
    t = it.tunnels("hub")[2]
    assert (t.dev, t.ike, t.local, t.remote) == ("vti-br2-mpls", "br2-mpls", "10.255.21.1", "10.255.21.2")
    assert (t.local_wan, t.remote_wan, t.peer_identity) == ("198.51.100.2", "198.51.100.10", "br2.sdwan.test")


def test_prefixes_are_hub_and_spoke(it):
    assert it.peers_of("hub") == ["br1", "br2"]
    assert it.prefixes("hub", "br1") == ["10.1.0.0/16"]
    assert it.peers_of("br1") == ["hub"]
    assert it.prefixes("br1", "hub") == ["10.0.0.0/16", "10.2.0.0/16"]
    assert it.prefixes("br2", "hub") == ["10.0.0.0/16", "10.1.0.0/16"]


def test_no_possible_vti_key_touches_the_mark_bits():
    # Site indexes are 0 to 9 and transport indexes 1 to 9 (lint rules 2 and 3).
    assert all(tunnel_key(s, t) & MARK_MASK == 0 for s in range(10) for t in range(1, 10))


def test_controller_url(it):
    assert it.controller_url("br1") == "https://ctl.sdwan.test:8443/v1/policy/br1"


def test_unknown_site_is_an_error(it):
    with pytest.raises(ValueError, match="unknown site br9"):
        it.policy_for("br9")


# ---- Policy version ----------------------------------------------------------------
def test_policy_version_default(it):
    p = it.policy()
    assert p["version"] == "cff62cd70e29"
    assert p["classes"]["voice"] == {
        "sla": {"max_rtt_ms": 150, "max_jitter_ms": 30, "max_loss_pct": 1},
        "prefer": ["mpls", "inet"],
    }
    assert p["classes"]["bulk"] == {"sla": {}, "prefer": ["inet", "mpls"]}


def test_policy_version_demo():
    assert load(REPO / "intents/demos/voice-prefers-inet.yaml").policy()["version"] == "ba167990388b"


def test_policy_version_ignores_comments_and_render_only_fields():
    text = INTENT.read_text()
    assert loads("# a new comment\n" + text).policy()["version"] == "cff62cd70e29"
    assert loads(text.replace("shape_mbps: 20}", "shape_mbps: 25}")).policy()["version"] == "cff62cd70e29"


def test_policy_version_follows_the_sla():
    text = INTENT.read_text().replace("max_rtt_ms: 150", "max_rtt_ms: 120")
    assert loads(text).policy()["version"] != "cff62cd70e29"


def test_policy_for_adds_the_site(it):
    p = it.policy_for("br1")
    assert (p["site"], p["version"]) == ("br1", "cff62cd70e29")


# ---- Loading -------------------------------------------------------------------------
def test_yaml_that_does_not_parse_is_a_lint_error():
    with pytest.raises(IntentError) as exc:
        loads("sites: [unclosed\n")
    assert len(exc.value.problems) == 1
    assert exc.value.problems[0].startswith("intent: YAML does not parse: ")


def test_duplicate_keys_are_refused():
    text = INTENT.read_text().replace("  interactive:\n    mark: 0x200", "  voice:\n    mark: 0x200")
    with pytest.raises(IntentError) as exc:
        loads(text)
    assert "duplicate key 'voice'" in exc.value.problems[0]


def test_missing_file():
    with pytest.raises(IntentError) as exc:
        load(REPO / "intents" / "nope.yaml")
    assert exc.value.problems[0].startswith("intent: can't read ")


def test_broken_demo_is_rejected():
    with pytest.raises(IntentError) as exc:
        load(REPO / "intents/demos/broken.yaml")
    assert exc.value.problems == ["app_classes: marks must be unique"]


# ---- One case per lint rule: (mutation, every expected problem) -----------------------
def _walk(d, path: str):
    *parents, last = path.split("/")
    for p in parents:
        d = d[int(p)] if isinstance(d, list) else d[p]
    return d, last


def _set(path: str, value):
    def mutate(d):
        parent, last = _walk(d, path)
        parent[last] = value

    return mutate


def _delete(path: str):
    def mutate(d):
        parent, last = _walk(d, path)
        del parent[last]

    return mutate


def _rename_br2(d):
    d["sites"]["branch-ottawa"] = d["sites"].pop("br2")
    for t in d["transports"].values():
        t["isp"]["ports"]["branch-ottawa"] = t["isp"]["ports"].pop("br2")


def _default_not_last(d):
    d["app_classes"]["bulk"] = d["app_classes"].pop("bulk")


def _move_br1_wan(d):
    d["sites"]["br1"]["wan"]["mpls"].update(address="198.51.99.6/30", gateway="198.51.99.5")


CASES = {
    # shape (rule 7 and the guards in front of every other rule)
    "missing-section": (_delete("qos"), ["intent: missing qos"]),
    "unknown-key": (_set("extra", 1), ["intent: unknown key extra"]),
    "site-name": (lambda d: d["sites"].update({"../x": {}}), ["sites: '../x' is not a valid name"]),
    "probe-int": (
        _set("overlay/probe/interval_ms", 200.5),
        ["overlay.probe.interval_ms: must be an integer"],
    ),
    "decision-int": (
        _set("overlay/decision/violation_evals", "3"),
        ["overlay.decision.violation_evals: must be an integer"],
    ),
    "probe-positive": (
        _set("overlay/probe/window", 0),
        [
            "overlay.probe.window: must be 1 or more",
            "overlay.probe.down_after: must not be larger than window",
        ],
    ),
    # rule 1
    "version": (_set("version", 2), ["version: must be 1"]),
    # rule 2
    "transport-index-dupe": (_set("transports/inet/index", 1), ["transports: indexes must be unique"]),
    "transport-index-range": (_set("transports/inet/index", 10), ["transports.inet.index: must be 1 to 9"]),
    "underlay": (
        _set("transports/inet/underlay", "203.0.113.0/33"),
        ["transports.inet.underlay: 203.0.113.0/33 is not a valid network"],
    ),
    "encap": (_set("transports/mpls/encap", "gre"), ["transports.mpls.encap: must be esp or udp"]),
    "isp-ports": (_delete("transports/inet/isp/ports/br2"), ["transports.inet.isp.ports: missing site br2"]),
    # rule 3
    "two-hubs": (_set("sites/br2/role", "hub"), ["sites: exactly one site must have role hub"]),
    "hub-index": (_set("sites/hub/index", 3), ["sites.hub.index: the hub's index must be 0"]),
    "site-index-dupe": (_set("sites/br2/index", 1), ["sites: indexes must be unique"]),
    "role": (_set("sites/br2/role", "spoke"), ["sites.br2.role: must be hub or branch"]),
    # rule 4
    "summary": (
        _set("sites/br1/summary", "10.1.0.0/33"),
        ["sites.br1.summary: 10.1.0.0/33 is not a valid network"],
    ),
    "summary-overlap": (
        _set("sites/br1/summary", "10.0.0.0/15"),
        ["sites: summaries of hub and br1 overlap"],
    ),
    "lan-outside-summary": (
        _set("sites/br1/lans/1/address", "10.9.20.1/24"),
        ["sites.br1.lans.eth1.20: 10.9.20.1/24 is outside the summary 10.1.0.0/16"],
    ),
    "vlan-needs-trunk": (
        _delete("sites/br1/trunk"),
        [
            "sites.br1.lans.eth1.10: a VLAN needs the site's trunk",
            "sites.br1.lans.eth1.20: a VLAN needs the site's trunk",
        ],
    ),
    # rule 5
    "wan-missing": (_delete("sites/br2/wan/inet"), ["sites.br2.wan: missing transport inet"]),
    "wan-outside-underlay": (
        _move_br1_wan,
        ["sites.br1.wan.mpls: address 198.51.99.6/30 is outside the underlay 198.51.100.0/24"],
    ),
    "gateway": (
        _set("sites/br1/wan/mpls/gateway", "198.51.100.9"),
        ["sites.br1.wan.mpls: gateway 198.51.100.9 is not on 198.51.100.4/30"],
    ),
    "shape": (
        _set("sites/br1/wan/inet/shape_mbps", 0),
        ["sites.br1.wan.inet.shape_mbps: must be a positive integer"],
    ),
    # rule 6
    "tunnel-net": (
        _set("overlay/tunnel_net", "10.255.0.0/24"),
        ["overlay.tunnel_net: must be /16 or larger"],
    ),
    "fail-closed": (
        _set("overlay/fail_closed", "10.0.0.0/16"),
        [
            "overlay.fail_closed: 10.0.0.0/16 does not cover 10.1.0.0/16",
            "overlay.fail_closed: 10.0.0.0/16 does not cover 10.2.0.0/16",
            "overlay.fail_closed: 10.0.0.0/16 does not cover 10.255.0.0/16",
        ],
    ),
    # rule 8
    "ifname-length": (
        _rename_br2,
        [
            "sites.hub: interface name vti-branch-ottawa-mpls is longer than 15 characters",
            "sites.hub: interface name vti-branch-ottawa-inet is longer than 15 characters",
        ],
    ),
    # rule 9
    "sla-key": (
        _set("sla_classes/realtime/max_latency_ms", 5),
        ["sla_classes.realtime: unknown key max_latency_ms"],
    ),
    "sla-negative": (
        _set("sla_classes/business/max_loss_pct", -1),
        ["sla_classes.business.max_loss_pct: must be a number at or above 0"],
    ),
    # rule 10
    "default-last": (
        _default_not_last,
        [
            "app_classes: the last class must be default",
            "app_classes.default.match: only the last class may have an empty match",
        ],
    ),
    "default-match": (
        _set("app_classes/default/match", {"tcp_ports": [22]}),
        ["app_classes.default.match: must be empty"],
    ),
    "marks-unique": (_set("app_classes/interactive/mark", 0x100), ["app_classes: marks must be unique"]),
    "mark-range": (
        _set("app_classes/voice/mark", 0x150),
        ["app_classes.voice.mark: must be 0x100 to 0xf00 in steps of 0x100"],
    ),
    "tables-unique": (_set("app_classes/interactive/table", 110), ["app_classes: tables must be unique"]),
    "table-range": (_set("app_classes/bulk/table", 253), ["app_classes.bulk.table: must be 1 to 252"]),
    "dscp": (_set("app_classes/voice/dscp", "ef2"), ["app_classes.voice.dscp: unknown DSCP name ef2"]),
    "sla-ref": (_set("app_classes/voice/sla", "gold"), ["app_classes.voice.sla: unknown SLA class gold"]),
    "prefer": (
        _set("app_classes/voice/prefer", ["mpls", "mpls"]),
        ["app_classes.voice.prefer: must list every transport exactly once"],
    ),
    "match-key": (
        _set("app_classes/interactive/match", {"dst_ports": [1]}),
        ["app_classes.interactive.match: unknown key dst_ports"],
    ),
    "zone": (
        _set("app_classes/voice/match/zones", ["phones"]),
        ["app_classes.voice.match.zones: unknown zone phones"],
    ),
    # rule 11
    "qos-missing": (_delete("qos/bulk"), ["qos: missing queue for bulk"]),
    "qos-classid": (_set("qos/interactive/classid", 10), ["qos: class IDs must be unique"]),
    "qos-rate-sum": (_set("qos/default/rate_pct", 40), ["qos: rate_pct adds up to 110, more than 100"]),
    "qos-ceil": (
        _set("qos/interactive/ceil_pct", 20),
        ["qos.interactive.ceil_pct: must be at least rate_pct"],
    ),
    "qos-leaf": (_set("qos/bulk/leaf", "sfq"), ["qos.bulk.leaf: must be pfifo or fq_codel"]),
    "qos-dscp": (_set("qos/voice/dscp", ["ef", "cs9"]), ["qos.voice.dscp: unknown DSCP name cs9"]),
    # rule 12
    "controller": (
        _set("controller/address", "10.0.30.10"),
        ["controller.address: 10.0.30.10 is not on one of the hub's LANs"],
    ),
}


@pytest.mark.parametrize("case", CASES)
def test_lint_rule(case):
    mutate, expected = CASES[case]
    assert problems(mutate) == expected


def test_lint_reports_every_problem_not_just_the_first():
    def two(d):
        d["version"] = 2
        d["app_classes"]["interactive"]["mark"] = 0x100

    assert problems(two) == ["version: must be 1", "app_classes: marks must be unique"]


def test_top_level_must_be_a_mapping():
    assert lint(["a"]) == ["intent: must be a mapping"]


def test_hosts_and_gateways(it):
    assert it.host("hub", "servers") == "10.0.10.10"  # dc-srv
    assert it.host("hub", "mgmt") == it.data["controller"]["address"]  # ctl
    assert (it.host("br1", "voice"), it.lan_ip("br1", "voice")) == ("10.1.20.10", "10.1.20.1")
    with pytest.raises(ValueError, match="hub has no LAN in zone voice"):
        it.host("hub", "voice")
