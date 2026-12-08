"""Load, lint and derive the SD-WAN intent (PROJECT_SPEC.md phase 4).

Every lab number lives here or in intent.yaml: VTI keys, tunnel /30s, interface and
IKE names, class marks and tables, rule priorities, ports and paths. Everything
else asks this module. Pure logic: the only I/O is `load()` reading one file.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

# ---- Constants the rest of the package uses ------------------------------------
MARK_MASK = 0xF00  # class marks live in bits 8 to 11, VTI keys below them (W11)
MAX_IFNAME = 15  # Linux IFNAMSIZ - 1 (W26)
VTI_PREFIX = "vti-"
MGMT_IF = "eth0"
IKE_PORTS = (500, 4500)
METRICS_HOST = "0.0.0.0"
METRICS_PORT = 9101
VOIP_METRICS_PORT = 9102
VOIP_PORT = 5004  # the voice class matches it (app_classes.voice)
IPERF_PORT = 5201  # the bulk class matches it (app_classes.bulk)
HOST_OCTET = 10  # the host on every LAN: br1-host 10.1.10.10, dc-srv 10.0.10.10, ctl 10.0.20.10
PROBE_DSCP = "cs6"  # probes ride the priority queue, like BFD (W37)
RULE_PREF_LOCAL = 900  # this site's own prefixes use main
RULE_PREF_LO = 950  # locally generated overlay traffic uses the default class (W27)
RULE_PREF_CLASS = 1000  # one rule per class mark from here up
TABLE_MAX = 252  # 253 to 255 are the kernel's default, main and local
QOS_PFIFO_LIMIT = 50  # packets, the voice queue's pfifo
QOS_FIFO_LIMIT = 100  # packets, the single queue of `qos.sh fifo`
SWANCTL_DIR = "/etc/swanctl"
CA_FILE = "sdwan-ca.crt"
POLICY_CACHE = "/var/lib/sdwan/policy.json"
DECISION_LOG = "/var/log/sdwan/decisions.jsonl"
SLA_KEYS = ("max_rtt_ms", "max_jitter_ms", "max_loss_pct")
MATCH_KEYS = ("zones", "udp_ports", "tcp_ports")
LEAVES = ("pfifo", "fq_codel")
DSCP = {
    "cs0": 0, "cs1": 8, "af11": 10, "af12": 12, "af13": 14, "cs2": 16, "af21": 18, "af22": 20,
    "af23": 22, "cs3": 24, "af31": 26, "af32": 28, "af33": 30, "cs4": 32, "af41": 34, "af42": 36,
    "af43": 38, "cs5": 40, "ef": 46, "cs6": 48, "cs7": 56,
}  # fmt: skip


def tos(dscp: str) -> int:
    """The TOS byte for a DSCP name: EF 46 gives 0xb8 (render rule 5)."""
    return DSCP[dscp] << 2


def tunnel_key(site_index: int, transport_index: int) -> int:
    """VTI key and IPsec SA mark: site index * 10 + transport index."""
    return site_index * 10 + transport_index


class IntentError(Exception):
    """The intent can't be used. `problems` lists every reason, not just the first."""

    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


# ---- Shape: types and names, before any rule looks at values --------------------
NAME = re.compile(r"[a-z][a-z0-9-]*\Z")  # sites, transports, zones, SLA classes, ISP nodes
CLASS = re.compile(r"[a-z][a-z0-9_]*\Z")  # app classes become nft chain names c_<class>
IFNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
DNS = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\Z")
PROPOSAL = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
DURATION = re.compile(r"[0-9]+[smhd]\Z")


@dataclass(frozen=True)
class Map:
    """A mapping of user-chosen names, each holding `schema`."""

    schema: Any
    key: re.Pattern[str]


LEAF_CHECKS = {
    "int": (lambda v: isinstance(v, int) and not isinstance(v, bool), "must be an integer"),
    "num": (lambda v: isinstance(v, (int, float)) and not isinstance(v, bool), "must be a number"),
    "str": (lambda v: isinstance(v, str), "must be a string"),
    "name": (lambda v: isinstance(v, str) and NAME.match(v), "must be a lowercase name"),
    "ifname": (lambda v: isinstance(v, str) and IFNAME.match(v), "is not a valid interface name"),
    "dns": (lambda v: isinstance(v, str) and DNS.match(v), "must be a DNS name"),
    "proposal": (lambda v: isinstance(v, str) and PROPOSAL.match(v), "is not a valid proposal"),
    "duration": (lambda v: isinstance(v, str) and DURATION.match(v), "must be a duration like 5s or 4h"),
}

SCHEMA = {
    "version": "int",
    "transports": Map(
        {
            "index": "int",
            "underlay": "str",
            "encap": "str",
            "cost": "str",
            "isp": {"node": "name", "ports": Map("ifname", NAME)},
            "baseline": {"delay_ms": "num", "jitter_ms": "num"},
        },
        NAME,
    ),
    "sites": Map(
        {
            "index": "int",
            "role": "str",
            "identity": "dns",
            "summary": "str",
            "trunk?": "ifname",
            "lans": [{"name": "ifname", "vlan?": "int", "address": "str", "zone": "name"}],
            "wan": Map(
                {"interface": "ifname", "address": "str", "gateway": "str", "shape_mbps": "int"}, NAME
            ),
        },
        NAME,
    ),
    "overlay": {
        "tunnel_net": "str",
        "mtu": "int",
        "fail_closed": "str",
        "probe": {
            "port": "int",
            "interval_ms": "int",
            "timeout_ms": "int",
            "window": "int",
            "down_after": "int",
        },
        "decision": {
            "interval_ms": "int",
            "violation_evals": "int",
            "preempt_hold_s": "int",
            "warmup_s": "int",
        },
    },
    "ike": {
        "proposals": "proposal",
        "esp_proposals": "proposal",
        "dpd_delay": "duration",
        "ike_rekey": "duration",
        "child_rekey": "duration",
        "replay_window": "int",
    },
    "sla_classes": Map({f"{k}?": "num" for k in SLA_KEYS}, NAME),
    "app_classes": Map(
        {
            "mark": "int",
            "table": "int",
            "dscp": "str",
            "sla": "str",
            "prefer": ["str"],
            "match": {"zones?": ["name"], "udp_ports?": ["int"], "tcp_ports?": ["int"]},
        },
        CLASS,
    ),
    "qos": Map(
        {
            "classid": "int",
            "prio": "int",
            "rate_pct": "int",
            "ceil_pct": "int",
            "dscp": ["str"],
            "leaf": "str",
        },
        CLASS,
    ),
    "controller": {"name": "dns", "address": "str", "port": "int", "poll_s": "int"},
}


def _join(path: str, key: object) -> str:
    return f"{path}.{key}" if path else str(key)


def _shape(value: Any, schema: Any, path: str, errs: list[str]) -> None:
    where = path or "intent"
    if isinstance(schema, str):
        ok, msg = LEAF_CHECKS[schema]
        if not ok(value):
            errs.append(f"{where}: {msg}")
    elif isinstance(schema, list):
        if not isinstance(value, list):
            errs.append(f"{where}: must be a list")
            return
        for i, item in enumerate(value):
            _shape(item, schema[0], f"{path}[{i}]", errs)
    elif isinstance(schema, Map):
        if not isinstance(value, dict):
            errs.append(f"{where}: must be a mapping")
            return
        for k, v in value.items():
            if not (isinstance(k, str) and schema.key.match(k)):
                errs.append(f"{where}: {k!r} is not a valid name")
            else:
                _shape(v, schema.schema, _join(path, k), errs)
    else:
        if not isinstance(value, dict):
            errs.append(f"{where}: must be a mapping")
            return
        known = {k.rstrip("?") for k in schema}
        for k, sub in schema.items():
            key = k.rstrip("?")
            if key in value:
                _shape(value[key], sub, _join(path, key), errs)
            elif not k.endswith("?"):
                errs.append(f"{where}: missing {key}")
        for k in value:
            if k not in known:
                errs.append(f"{where}: unknown key {k}")


# ---- Rules -------------------------------------------------------------------------
def _net(text: str) -> ipaddress.IPv4Network | None:
    try:
        return ipaddress.IPv4Network(text)
    except ValueError:
        return None


def _iface(text: str) -> ipaddress.IPv4Interface | None:
    try:
        return ipaddress.IPv4Interface(text)
    except ValueError:
        return None


def _addr(text: str) -> ipaddress.IPv4Address | None:
    try:
        return ipaddress.IPv4Address(text)
    except ValueError:
        return None


def _dupes(values: list) -> bool:
    return len(set(values)) != len(values)


def _lint_transports(d: dict, e: list[str]) -> None:
    T, S = d["transports"], d["sites"]
    if not T:
        e.append("transports: at least one transport is needed")
    if _dupes([t["index"] for t in T.values()]):
        e.append("transports: indexes must be unique")
    for name, t in T.items():
        p = f"transports.{name}"
        if not 1 <= t["index"] <= 9:
            e.append(f"{p}.index: must be 1 to 9")
        if _net(t["underlay"]) is None:
            e.append(f"{p}.underlay: {t['underlay']} is not a valid network")
        if t["encap"] not in ("esp", "udp"):
            e.append(f"{p}.encap: must be esp or udp")
        ports = t["isp"]["ports"]
        e.extend(f"{p}.isp.ports: missing site {s}" for s in S if s not in ports)
        e.extend(f"{p}.isp.ports: unknown site {s}" for s in ports if s not in S)


def _lint_sites(d: dict, e: list[str]) -> None:
    S = d["sites"]
    for s, v in S.items():
        if v["role"] not in ("hub", "branch"):
            e.append(f"sites.{s}.role: must be hub or branch")
        if not 0 <= v["index"] <= 9:
            e.append(f"sites.{s}.index: must be 0 to 9")
    hubs = [s for s, v in S.items() if v["role"] == "hub"]
    if len(hubs) != 1:
        e.append("sites: exactly one site must have role hub")
    elif S[hubs[0]]["index"] != 0:
        e.append(f"sites.{hubs[0]}.index: the hub's index must be 0")
    if _dupes([v["index"] for v in S.values()]):
        e.append("sites: indexes must be unique")

    nets = {}
    for s, v in S.items():
        n = _net(v["summary"])
        if n is None:
            e.append(f"sites.{s}.summary: {v['summary']} is not a valid network")
        else:
            nets[s] = n
    names = list(nets)
    for i, a in enumerate(names):
        e.extend(
            f"sites: summaries of {a} and {b} overlap" for b in names[i + 1 :] if nets[a].overlaps(nets[b])
        )

    for s, v in S.items():
        if _dupes([lan["name"] for lan in v["lans"]]):
            e.append(f"sites.{s}.lans: names must be unique")
        for lan in v["lans"]:
            p = f"sites.{s}.lans.{lan['name']}"
            ip = _iface(lan["address"])
            if ip is None:
                e.append(f"{p}.address: {lan['address']} is not a valid address")
            elif s in nets and ip.ip not in nets[s]:
                e.append(f"{p}: {lan['address']} is outside the summary {v['summary']}")
            if "vlan" in lan:
                if "trunk" not in v:
                    e.append(f"{p}: a VLAN needs the site's trunk")
                if not 1 <= lan["vlan"] <= 4094:
                    e.append(f"{p}.vlan: must be 1 to 4094")


def _lint_wans(d: dict, e: list[str]) -> None:
    T, S = d["transports"], d["sites"]
    for s, v in S.items():
        e.extend(f"sites.{s}.wan: missing transport {t}" for t in T if t not in v["wan"])
        for t, w in v["wan"].items():
            p = f"sites.{s}.wan.{t}"
            if t not in T:
                e.append(f"{p}: unknown transport")
                continue
            ip, gw, under = _iface(w["address"]), _addr(w["gateway"]), _net(T[t]["underlay"])
            if ip is None:
                e.append(f"{p}.address: {w['address']} is not a valid address")
            elif under is not None and ip.ip not in under:
                e.append(f"{p}: address {w['address']} is outside the underlay {T[t]['underlay']}")
            if gw is None:
                e.append(f"{p}.gateway: {w['gateway']} is not a valid address")
            elif ip is not None and (gw not in ip.network or gw == ip.ip):
                e.append(f"{p}: gateway {w['gateway']} is not on {ip.network}")
            if w["shape_mbps"] <= 0:
                e.append(f"{p}.shape_mbps: must be a positive integer")


def _lint_overlay(d: dict, e: list[str]) -> None:
    o, S = d["overlay"], d["sites"]
    tn, fc = _net(o["tunnel_net"]), _net(o["fail_closed"])
    if tn is None:
        e.append(f"overlay.tunnel_net: {o['tunnel_net']} is not a valid network")
    elif tn.prefixlen > 16:
        e.append("overlay.tunnel_net: must be /16 or larger")
    if fc is None:
        e.append(f"overlay.fail_closed: {o['fail_closed']} is not a valid network")
    summaries = [(s, _net(v["summary"])) for s, v in S.items()]
    covered = [n for _, n in summaries if n is not None] + ([tn] if tn is not None else [])
    if fc is not None:
        e.extend(f"overlay.fail_closed: {fc} does not cover {n}" for n in covered if not n.subnet_of(fc))
    if tn is not None:
        e.extend(
            f"overlay.tunnel_net: overlaps the summary of {s}" for s, n in summaries if n and n.overlaps(tn)
        )
    if not 576 <= o["mtu"] <= 9000:
        e.append("overlay.mtu: must be 576 to 9000")
    for group in ("probe", "decision"):
        for k, v in o[group].items():
            low = 0 if k == "warmup_s" else 1
            if v < low:
                e.append(f"overlay.{group}.{k}: must be {low} or more")
    if not 1 <= o["probe"]["port"] <= 65535:
        e.append("overlay.probe.port: must be 1 to 65535")
    if o["probe"]["down_after"] > o["probe"]["window"]:
        e.append("overlay.probe.down_after: must not be larger than window")
    if d["ike"]["replay_window"] < 0:
        e.append("ike.replay_window: must be 0 or more")


def _lint_names(d: dict, e: list[str]) -> None:
    """Rule 8: VTI keys clear of the mark bits, interface names within 15 characters."""
    T, S = d["transports"], d["sites"]
    hubs = [s for s, v in S.items() if v["role"] == "hub"]
    for s, v in S.items():
        names = [lan["name"] for lan in v["lans"]] + [w["interface"] for w in v["wan"].values()]
        names += [v["trunk"]] if "trunk" in v else []
        if len(hubs) == 1:
            at_hub = s == hubs[0]
            peers = [b for b in S if b != s] if at_hub else [hubs[0]]
            names += [_vti_name(at_hub, p, t) for p in peers for t in T]
            keys = [] if at_hub else [tunnel_key(v["index"], tv["index"]) for tv in T.values()]
            e.extend(
                f"sites.{s}: VTI key {k} overlaps the class mark bits ({MARK_MASK:#x})"
                for k in keys
                if k & MARK_MASK
            )
        e.extend(
            f"sites.{s}: interface name {n} is longer than {MAX_IFNAME} characters"
            for n in dict.fromkeys(names)
            if len(n) > MAX_IFNAME
        )


def _lint_classes(d: dict, e: list[str]) -> None:
    A, T, SLA = d["app_classes"], d["transports"], d["sla_classes"]
    zones = {lan["zone"] for v in d["sites"].values() for lan in v["lans"]}
    for c, v in SLA.items():
        e.extend(f"sla_classes.{c}.{k}: must be a number at or above 0" for k, x in v.items() if x < 0)
    names = list(A)
    if not names or names[-1] != "default":
        e.append("app_classes: the last class must be default")
    elif A["default"]["match"]:
        e.append("app_classes.default.match: must be empty")
    e.extend(
        f"app_classes.{c}.match: only the last class may have an empty match"
        for c in names[:-1]
        if not A[c]["match"]
    )
    if _dupes([v["mark"] for v in A.values()]):
        e.append("app_classes: marks must be unique")
    if _dupes([v["table"] for v in A.values()]):
        e.append("app_classes: tables must be unique")
    if _dupes([v["dscp"] for v in A.values()]):
        e.append("app_classes: dscp values must be unique")
    for c, v in A.items():
        p = f"app_classes.{c}"
        if not (0x100 <= v["mark"] <= MARK_MASK and v["mark"] % 0x100 == 0):
            e.append(f"{p}.mark: must be 0x100 to {MARK_MASK:#x} in steps of 0x100")
        if not 1 <= v["table"] <= TABLE_MAX:
            e.append(f"{p}.table: must be 1 to {TABLE_MAX}")
        if v["dscp"] not in DSCP:
            e.append(f"{p}.dscp: unknown DSCP name {v['dscp']}")
        if v["sla"] not in SLA:
            e.append(f"{p}.sla: unknown SLA class {v['sla']}")
        if sorted(v["prefer"]) != sorted(T):
            e.append(f"{p}.prefer: must list every transport exactly once")
        m = v["match"]
        e.extend(f"{p}.match.zones: unknown zone {z}" for z in m.get("zones", []) if z not in zones)
        for k in ("udp_ports", "tcp_ports"):
            e.extend(
                f"{p}.match.{k}: port {x} is not 1 to 65535" for x in m.get(k, []) if not 1 <= x <= 65535
            )


def _lint_qos(d: dict, e: list[str]) -> None:
    Q, A = d["qos"], d["app_classes"]
    e.extend(f"qos: missing queue for {c}" for c in A if c not in Q)
    e.extend(f"qos.{q}: no app class named {q}" for q in Q if q not in A)
    if _dupes([v["classid"] for v in Q.values()]):
        e.append("qos: class IDs must be unique")
    total = sum(v["rate_pct"] for v in Q.values())
    if total > 100:
        e.append(f"qos: rate_pct adds up to {total}, more than 100")
    for q, v in Q.items():
        p = f"qos.{q}"
        if not 2 <= v["classid"] <= 99:
            e.append(f"{p}.classid: must be 2 to 99")  # 1:1 is the root class
        if not 0 <= v["prio"] <= 7:
            e.append(f"{p}.prio: must be 0 to 7")
        if not 1 <= v["rate_pct"] <= 100:
            e.append(f"{p}.rate_pct: must be 1 to 100")
        if v["ceil_pct"] < v["rate_pct"]:
            e.append(f"{p}.ceil_pct: must be at least rate_pct")
        elif v["ceil_pct"] > 100:
            e.append(f"{p}.ceil_pct: must be 100 or less")
        if v["leaf"] not in LEAVES:
            e.append(f"{p}.leaf: must be pfifo or fq_codel")
        e.extend(f"{p}.dscp: unknown DSCP name {x}" for x in v["dscp"] if x not in DSCP)


def _lint_controller(d: dict, e: list[str]) -> None:
    c = d["controller"]
    ip = _addr(c["address"])
    hub_lans = [
        _iface(lan["address"]) for v in d["sites"].values() if v["role"] == "hub" for lan in v["lans"]
    ]
    if ip is None:
        e.append(f"controller.address: {c['address']} is not a valid address")
    elif not any(n is not None and ip in n.network for n in hub_lans):
        e.append(f"controller.address: {c['address']} is not on one of the hub's LANs")
    if not 1 <= c["port"] <= 65535:
        e.append("controller.port: must be 1 to 65535")
    if c["poll_s"] < 1:
        e.append("controller.poll_s: must be 1 or more")


def lint(data: Any) -> list[str]:
    """Every problem with a parsed intent, in a stable order. Empty means usable."""
    errs: list[str] = []
    _shape(data, SCHEMA, "", errs)
    if errs:
        return errs  # the rules below need the right shape
    if data["version"] != 1:
        errs.append("version: must be 1")
    for rule in (_lint_transports, _lint_sites, _lint_wans, _lint_overlay, _lint_names):
        rule(data, errs)
    for rule in (_lint_classes, _lint_qos, _lint_controller):
        rule(data, errs)
    return errs


# ---- Loading -----------------------------------------------------------------------
class UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that refuses duplicate keys instead of keeping the last one."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"duplicate key {key!r}", key_node.start_mark
                )
            seen.add(key)
        return super().construct_mapping(node, deep)


def loads(text: str, source: str = "intent.yaml") -> Intent:
    try:
        data = yaml.load(text, Loader=UniqueKeyLoader)  # a SafeLoader subclass
    except yaml.YAMLError as exc:
        raise IntentError([f"intent: YAML does not parse: {' '.join(str(exc).split())}"]) from exc
    problems = lint(data)
    if problems:
        raise IntentError(problems)
    return Intent(data, source)


def load(path: str | Path) -> Intent:
    path = Path(path)
    try:
        text = path.read_text()
    except (OSError, UnicodeDecodeError) as exc:
        raise IntentError([f"intent: can't read {path}: {exc}"]) from exc
    return loads(text, source=path.name)


# ---- Derived numbers and names --------------------------------------------------
def _vti_name(at_hub: bool, peer: str, transport: str) -> str:
    return f"{VTI_PREFIX}{peer}-{transport}" if at_hub else f"{VTI_PREFIX}{transport}"


@dataclass(frozen=True)
class Tunnel:
    """One tunnel as one end sees it."""

    peer: str
    transport: str
    key: int
    dev: str  # the VTI
    ike: str  # IKE connection and CHILD_SA name
    local: str  # tunnel addresses inside the /30
    remote: str
    prefixlen: int
    local_wan: str  # underlay addresses
    remote_wan: str
    encap: str  # esp or udp
    peer_identity: str


class Intent:
    """A linted intent and everything derived from it."""

    def __init__(self, data: dict, source: str = "intent.yaml"):
        self.data, self.source = data, source
        S, T = data["sites"], data["transports"]
        self.hub = next(s for s, v in S.items() if v["role"] == "hub")
        self.branches = sorted((s for s in S if s != self.hub), key=lambda s: S[s]["index"])
        self.sites = [self.hub, *self.branches]
        self.transports = sorted(T, key=lambda t: T[t]["index"])
        self.classes = list(data["app_classes"])  # intent order is match order

    def site(self, name: str) -> dict:
        if name not in self.data["sites"]:
            raise ValueError(f"unknown site {name}")
        return self.data["sites"][name]

    def is_hub(self, site: str) -> bool:
        return site == self.hub

    def key(self, branch: str, transport: str) -> int:
        return tunnel_key(self.site(branch)["index"], self.data["transports"][transport]["index"])

    def tunnel_net(self, branch: str, transport: str) -> ipaddress.IPv4Network:
        base = ipaddress.IPv4Network(self.data["overlay"]["tunnel_net"]).network_address
        return ipaddress.IPv4Network((int(base) + self.key(branch, transport) * 256, 30))

    def peers_of(self, site: str) -> list[str]:
        self.site(site)
        return list(self.branches) if self.is_hub(site) else [self.hub]

    def prefixes(self, site: str, peer: str) -> list[str]:
        """What `site` reaches through `peer`: the hub reaches each branch's summary, a
        branch reaches the hub's and every other branch's summary (hub and spoke)."""
        if self.is_hub(site):
            return [self.site(peer)["summary"]]
        return [self.site(s)["summary"] for s in self.sites if s != site]

    def tunnels(self, site: str) -> list[Tunnel]:
        out = []
        at_hub = self.is_hub(site)
        for peer in self.peers_of(site):
            branch = peer if at_hub else site
            for t in self.transports:
                net = self.tunnel_net(branch, t)
                hub_ip, br_ip = str(net[1]), str(net[2])
                out.append(
                    Tunnel(
                        peer=peer,
                        transport=t,
                        key=self.key(branch, t),
                        dev=_vti_name(at_hub, peer, t),
                        ike=f"{peer}-{t}",
                        local=hub_ip if at_hub else br_ip,
                        remote=br_ip if at_hub else hub_ip,
                        prefixlen=net.prefixlen,
                        local_wan=self.wan_ip(site, t),
                        remote_wan=self.wan_ip(peer, t),
                        encap=self.data["transports"][t]["encap"],
                        peer_identity=self.site(peer)["identity"],
                    )
                )
        return out

    def lan_ip(self, site: str, zone: str) -> str:
        """The edge's own address on its LAN in `zone` (the hosts' gateway)."""
        return str(self._lan(site, zone).ip)

    def host(self, site: str, zone: str) -> str:
        """The lab host on that LAN: its network address plus HOST_OCTET."""
        return str(self._lan(site, zone).network.network_address + HOST_OCTET)

    def _lan(self, site: str, zone: str) -> ipaddress.IPv4Interface:
        for lan in self.site(site)["lans"]:
            if lan["zone"] == zone:
                return ipaddress.IPv4Interface(lan["address"])
        raise ValueError(f"{site} has no LAN in zone {zone}")

    def wan_ip(self, site: str, transport: str) -> str:
        return str(ipaddress.IPv4Interface(self.site(site)["wan"][transport]["address"]).ip)

    def controller_url(self, site: str) -> str:
        c = self.data["controller"]
        return f"https://{c['name']}:{c['port']}/v1/policy/{site}"

    def policy(self) -> dict:
        """What the controller serves, plus a version that changes only when it does."""
        A, SLA = self.data["app_classes"], self.data["sla_classes"]
        body = {"classes": {c: {"sla": dict(SLA[A[c]["sla"]]), "prefer": list(A[c]["prefer"])} for c in A}}
        digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
        return {**body, "version": digest.hexdigest()[:12]}

    def policy_for(self, site: str) -> dict:
        self.site(site)
        return {**self.policy(), "site": site}
