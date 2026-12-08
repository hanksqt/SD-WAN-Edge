"""verify/scenarios.yaml: load it and refuse anything the runner couldn't run.

Every problem is collected (unknown step, unknown or missing argument, wrong type,
duplicate id, a name the intent or the topology doesn't know) and raised together
as ScenarioError: the CLI prints them and exits 3.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..intent import Intent, UniqueKeyLoader
from .docker import CONTAINER_CMDS
from .impair import PROFILES
from .lab import DATA_ZONE, QOS_MODES, SERVER_ZONE, VOICE_ZONE

SCENARIOS = "verify/scenarios.yaml"
GROUPS = ("core", "break", "slow")
MARKS = ("impair", "clear", "push_intent")  # what `since` can name
IKE_STATES = ("ESTABLISHED", "not ESTABLISHED")


class ScenarioError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Step:
    kind: str
    args: object  # a mapping for most steps, a scalar for sleep, host and push_intent


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    group: str
    steps: list[Step]
    cleanup: list[Step] = field(default_factory=list)
    keep_state_from: str | None = None
    destructive: bool = False


# ---- Argument checks: each returns an error string or None ---------------------------
def _str(v):
    return None if isinstance(v, str) and v else "must be a non-empty string"


def _int(v):
    return None if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else "must be an integer >= 0"


def _num(v):
    return (
        None if isinstance(v, int | float) and not isinstance(v, bool) and v >= 0 else "must be a number >= 0"
    )


def _pos(v):
    return _num(v) or (None if v > 0 else "must be above 0")


def _bool(v):
    return None if isinstance(v, bool) else "must be true or false"


def _regex(v):
    if err := _str(v):
        return err
    try:
        re.compile(v)
    except re.error as exc:
        return f"is not a valid regex: {exc}"
    return None


def _one_of(choices):
    return lambda v: None if v in choices else f"must be one of {', '.join(map(str, choices))}"


def _list_of(check):
    def run(v):
        if not isinstance(v, list) or not v:
            return "must be a non-empty list"
        return next((f"item {i}: {e}" for i, x in enumerate(v) if (e := check(x))), None)

    return run


def _map(required: dict, optional: dict | None = None):
    def run(v):
        if not isinstance(v, dict):
            return "must be a mapping"
        errs = [f"missing {k}" for k in required if k not in v]
        errs += [f"unknown key {k}" for k in v if k not in required and k not in (optional or {})]
        for k, x in v.items():
            check = required.get(k) or (optional or {}).get(k)
            if check and (e := check(x)):
                errs.append(f"{k} {e}")
        return "; ".join(errs) or None

    return run


def _path(v):
    return None if v is None else _str(v)


ARGS = {
    "node": _str, "cmd": _str, "expect_rc": _int, "expect_out": _regex, "expect_not": _regex,
    "expect_count": _map({"regex": _regex, "min": _int}),
    "conns": _list_of(_str), "state": _one_of(IKE_STATES), "timeout": _pos, "record": _str,
    "since": _one_of(MARKS), "min": _num, "max": _num,
    "iface": _str, "filter": _str, "seconds": _pos, "while": _map({"node": _str, "cmd": _str}),
    "from": _str, "stream": _int,
    "max_loss_pct": _num, "max_gap_ms": _num, "max_jitter_ms": _num, "min_mos": _num,
    "dst": _str, "mark": _str, "expect_dev": _str,
    "site": _str, "peer": _str, "class": _str, "path": _path, "reason": _str,
    "transport": _str, "profile": _one_of(tuple(PROFILES)), "profiles": _list_of(_one_of(tuple(PROFILES))),
    "on_s": _pos, "off_s": _pos, "cycles": _int, "every": _pos, "hold": _pos, "seed": _int,
    "mode": _one_of(QOS_MODES), "sites": _list_of(_str),
    "name": _str, "file": _str, "regex": _regex, "version": _str, "controller_ok": _bool,
}  # fmt: skip
ARGS["expect"] = lambda v: (
    "must be a non-empty mapping of class to transport"
    if not isinstance(v, dict) or not v or not all(isinstance(t, str) for t in v.values())
    else None
)

# step -> (required, optional) argument names; a check function for the scalar steps.
STEPS: dict[str, tuple[tuple[str, ...], tuple[str, ...]] | object] = {
    "exec": (("node", "cmd"), ("expect_rc", "expect_out", "expect_not", "expect_count")),
    "wait_ike": (("node", "conns", "state", "timeout"), ("record", "since", "min")),
    "capture": (("node", "iface", "filter", "seconds"), ("min", "max", "while")),
    "voip_start": (("from", "stream", "seconds"), ()),
    "voip_check": (("stream",), ("max_loss_pct", "max_gap_ms", "max_jitter_ms", "min_mos", "record")),
    "route_get": (("node", "dst", "mark", "expect_dev"), ()),
    "state": (("site", "peer", "expect"), ()),
    "wait_class": (("site", "peer", "class", "path", "timeout"), ("record", "since", "min", "reason")),
    "hold_class": (("site", "peer", "class", "path", "seconds"), ()),
    "impair": (("site", "transport", "profile"), ()),
    "clear": ((), ("site", "transport")),
    "flap": (("site", "transport", "profile", "on_s", "off_s", "cycles"), ()),
    "chaos": (("site", "profiles", "every", "hold", "seconds", "seed"), ()),
    "switches_mark": (("site", "peer", "class"), ()),
    "switches_check": (("site", "peer", "class", "max"), ()),
    "qos": (("mode", "sites"), ()),
    "iperf": (("from", "seconds"), ()),
    "counter": (("node", "name", "max"), ()),
    "wait_log": (("node", "file", "regex", "timeout"), ()),
    "wait_policy": (("site", "timeout"), ("version", "controller_ok", "record")),
    "push_intent": _str,
    "docker": (("cmd", "node"), ()),
    "host": _str,
    "sleep": _pos,
}


def _check_step(raw, where: str) -> tuple[Step | None, list[str]]:
    if not isinstance(raw, dict) or len(raw) != 1:
        return None, [f"{where}: a step is a mapping with exactly one key, the step type"]
    kind, args = next(iter(raw.items()))
    spec = STEPS.get(kind)
    if spec is None:
        return None, [f"{where}: unknown step {kind!r}"]
    where = f"{where} ({kind})"
    if not isinstance(spec, tuple):
        err = spec(args)
        return Step(kind, args), [f"{where}: {err}"] if err else []
    required, optional = spec
    if args is None and not required:
        args = {}
    if not isinstance(args, dict):
        return None, [f"{where}: arguments must be a mapping"]
    problems = [f"{where}: missing argument {a}" for a in required if a not in args]
    problems += [
        f"{where}: unknown argument {a}"
        + (" (YAML reads unquoted on/off/yes/no as booleans)" if isinstance(a, bool) else "")
        for a in args
        if a not in required and a not in optional
    ]
    for a, v in args.items():
        if a in ARGS and (a in required or a in optional) and (err := ARGS[a](v)):
            problems.append(f"{where}: {a} {err}")
    if kind == "capture" and "min" not in args and "max" not in args:
        problems.append(f"{where}: needs min, max or both")
    if kind == "wait_policy" and "version" not in args and "controller_ok" not in args:
        problems.append(f"{where}: needs version, controller_ok or both")
    timing = (args.get("hold"), args.get("every"))
    if kind == "chaos" and not any(map(_pos, timing)) and timing[0] > timing[1]:
        problems.append(f"{where}: hold must not be longer than every")
    return Step(kind, args), problems


def _check_names(step: Step, where: str, it: Intent, nodes: list[str]) -> list[str]:
    """Names the intent and topology must know. Only called for steps that passed _check_step."""
    a = step.args if isinstance(step.args, dict) else {}
    where = f"{where} ({step.kind})"
    problems = []
    if "node" in a and a["node"] not in nodes:
        problems.append(f"{where}: unknown node {a['node']}")
    if "while" in a and a["while"]["node"] not in nodes:
        problems.append(f"{where}: unknown node {a['while']['node']}")
    if step.kind == "docker" and a["cmd"] not in CONTAINER_CMDS:
        problems.append(f"{where}: cmd must be one of {', '.join(CONTAINER_CMDS)}")
    if step.kind == "route_get" and a["node"] in nodes and a["node"] not in it.sites:
        problems.append(f"{where}: {a['node']} is not an edge")
    site = a.get("site")
    if site is not None and site not in it.sites:
        problems.append(f"{where}: unknown site {site}")
    for s in a.get("sites", []):
        if s not in it.sites:
            problems.append(f"{where}: unknown site {s}")
    if "from" in a and a["from"] not in it.branches:
        problems.append(f"{where}: from must be a branch ({', '.join(it.branches)})")
    if "peer" in a and site in it.sites and a["peer"] not in it.peers_of(site):
        problems.append(f"{where}: {a['peer']} is not a peer of {site}")
    transports = [a["transport"]] if "transport" in a else []
    transports += [p for p in [a.get("path")] if p is not None]
    transports += list(a.get("expect", {}).values())
    problems += [f"{where}: unknown transport {t}" for t in transports if t not in it.transports]
    classes = [a["class"]] if "class" in a else []
    classes += list(a.get("expect", {}))
    problems += [f"{where}: unknown class {c}" for c in classes if c not in it.classes]
    return problems


def _check_defaults(d, it: Intent) -> list[str]:
    """The file's `defaults` are documentation for its commands: they must match the intent."""
    if d is None:
        return []
    if not isinstance(d, dict):
        return ["defaults: must be a mapping"]
    want = {
        "dc_srv": it.host(it.hub, SERVER_ZONE),
        "voice_src": {b: it.host(b, VOICE_ZONE) for b in it.branches},
        "data_src": {b: it.host(b, DATA_ZONE) for b in it.branches},
    }
    return [f"defaults: {k} is {d.get(k)!r}, the intent says {v!r}" for k, v in want.items() if d.get(k) != v]


SCENARIO_KEYS = {"id", "title", "group", "steps", "cleanup", "keep_state_from", "destructive"}


def parse(data, it: Intent, nodes: list[str]) -> list[Scenario]:
    if not isinstance(data, dict) or not isinstance(data.get("scenarios"), list) or not data["scenarios"]:
        raise ScenarioError(["scenarios: the file needs a non-empty `scenarios` list"])
    problems = [f"unknown top-level key {k}" for k in data if k not in ("defaults", "scenarios")]
    problems += _check_defaults(data.get("defaults"), it)
    out: list[Scenario] = []
    seen: list[str] = []
    for n, raw in enumerate(data["scenarios"], 1):
        if not isinstance(raw, dict):
            problems.append(f"scenario {n}: must be a mapping")
            continue
        sid = raw.get("id") if isinstance(raw.get("id"), str) else f"scenario {n}"
        problems += [f"{sid}: missing {k}" for k in ("id", "title", "group", "steps") if k not in raw]
        problems += [f"{sid}: unknown key {k}" for k in raw if k not in SCENARIO_KEYS]
        if sid in seen:
            problems.append(f"{sid}: duplicate id")
        if "group" in raw and raw["group"] not in GROUPS:
            problems.append(f"{sid}: group must be one of {', '.join(GROUPS)}")
        if "title" in raw and _str(raw["title"]):
            problems.append(f"{sid}: title must be a non-empty string")
        if "destructive" in raw and _bool(raw["destructive"]):
            problems.append(f"{sid}: destructive must be true or false")
        keep = raw.get("keep_state_from")
        if keep is not None and keep not in seen:
            problems.append(f"{sid}: keep_state_from {keep} must name an earlier scenario")
        lists = {}
        for part in ("steps", "cleanup"):
            items = raw.get(part, [])
            if not isinstance(items, list) or (part == "steps" and not items):
                problems.append(f"{sid}: {part} must be a {'non-empty ' if part == 'steps' else ''}list")
                items = []
            lists[part] = []
            for i, s in enumerate(items, 1):
                where = f"{sid} {'step' if part == 'steps' else 'cleanup'} {i}"
                step, errs = _check_step(s, where)
                problems += errs
                if step is not None and not errs:
                    problems += _check_names(step, where, it, nodes)
                    lists[part].append(step)
        started = set()
        for i, s in enumerate(lists["steps"], 1):
            if s.kind == "voip_start":
                started.add(s.args["stream"])
            elif s.kind == "voip_check" and s.args["stream"] not in started:
                problems.append(
                    f"{sid} step {i} (voip_check): stream {s.args['stream']} isn't started before it"
                )
        seen.append(sid)
        out.append(
            Scenario(
                sid, raw.get("title", ""), raw.get("group", ""), lists["steps"], lists["cleanup"],
                keep, raw.get("destructive", False) is True,
            )
        )  # fmt: skip
    for g in GROUPS:
        group = [s for s in out if s.group == g]
        for s in group[:-1]:
            if s.destructive:
                problems.append(f"{s.id}: destructive, so it must be the last {g} scenario")
    if problems:
        raise ScenarioError(problems)
    return out


def load(path: str | Path, it: Intent, nodes: list[str]) -> list[Scenario]:
    try:
        data = yaml.load(Path(path).read_text(), Loader=UniqueKeyLoader)  # a SafeLoader subclass
    except (OSError, UnicodeDecodeError) as exc:
        raise ScenarioError([f"{path}: can't read: {exc}"]) from exc
    except yaml.YAMLError as exc:
        raise ScenarioError([f"{path}: YAML does not parse: {' '.join(str(exc).split())}"]) from exc
    return parse(data, it, nodes)


def select(scenarios: list[Scenario], group: str, only: list[str] | None = None) -> list[Scenario]:
    """`only` picks by id from every group, in file order. Otherwise one group, or "all"."""
    if only:
        unknown = [i for i in only if i not in {s.id for s in scenarios}]
        if unknown:
            raise ScenarioError([f"unknown scenario {i}" for i in unknown])
        return [s for s in scenarios if s.id in only]
    return [s for s in scenarios if group == "all" or s.group == group]
