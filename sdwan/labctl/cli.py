"""`sdwan lab ...` command handlers. Exit codes: 0 ok, 1 checks failed, 2 runtime error, 3 bad input."""

from __future__ import annotations

import argparse
import json
import sys

import yaml

from ..intent import IntentError
from . import report
from .checks import CHECKS
from .docker import DockerError
from .impair import IMPAIR_SH, impair_cmd
from .lab import CTL_DIR, Lab, LabError, publish_intent, wait_ready
from .runner import Runner
from .scenarios import SCENARIOS, ScenarioError, load, select

TOPOLOGY = "sdwan.clab.yml"


def _problems(source: str, problems: list[str]) -> None:
    for p in problems:
        print(f"{source}: {p}", file=sys.stderr)


def _lab(args: argparse.Namespace, need_running: bool = True) -> Lab | int:
    """A Lab (for a running lab unless need_running is False), or the exit code to return."""
    try:
        lab = Lab.from_files(args.intent, getattr(args, "topology", TOPOLOGY))
    except IntentError as exc:
        _problems(args.intent, exc.problems)
        return 3
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"sdwan lab: {exc}", file=sys.stderr)
        return 3
    return _running(lab) if need_running else lab


def _running(lab: Lab) -> Lab | int:
    try:
        up = lab.running()
    except DockerError as exc:
        print(f"sdwan lab: {exc}", file=sys.stderr)
        return 2
    if not up & set(lab.nodes):
        print("sdwan lab: the lab is not deployed (make deploy)", file=sys.stderr)
        return 2
    return lab


def cmd_wait(args: argparse.Namespace) -> int:
    lab = _lab(args)
    if isinstance(lab, int):
        return lab
    pending = wait_ready(lab, args.timeout)
    if pending:
        print(f"not ready after {args.timeout}s: {', '.join(pending)}", file=sys.stderr)
        return 1
    print(f"all {len(lab.nodes)} nodes ready")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    check = CHECKS.get(args.check)
    if check is None:
        print(f"sdwan lab check {args.check}: not implemented", file=sys.stderr)
        return 2
    lab = _lab(args)
    if isinstance(lab, int):
        return lab
    try:
        results = check(lab)
    except (DockerError, LabError) as exc:
        print(f"sdwan lab check {args.check}: {exc}", file=sys.stderr)
        return 2
    for r in results:
        print(f"{'PASS' if r.ok else 'FAIL'}  {r.name}" + (f"  [{r.detail}]" if r.detail else ""))
    return 0 if all(r.ok for r in results) else 1


def cmd_state(args: argparse.Namespace) -> int:
    lab = _lab(args)
    if isinstance(lab, int):
        return lab
    if args.site not in lab.edges:
        print(f"sdwan lab state: unknown site {args.site} (edges: {', '.join(lab.edges)})", file=sys.stderr)
        return 3
    try:
        st = lab.state(args.site)
    except LabError as exc:
        print(f"sdwan lab state: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(st, indent=2, sort_keys=True))
    return 0


def cmd_impair(args: argparse.Namespace) -> int:
    lab = _lab(args)
    if isinstance(lab, int):
        return lab
    try:
        node, cmd = impair_cmd(lab.intent, args.site, args.transport, args.profile)
    except ValueError as exc:
        print(f"sdwan lab impair: {exc}", file=sys.stderr)
        return 3
    try:
        lab.impair(args.site, args.transport, args.profile)
    except (DockerError, LabError) as exc:
        print(f"sdwan lab impair: {exc}", file=sys.stderr)
        return 2
    port, delay, jitter, loss = cmd.removeprefix(f"{IMPAIR_SH} ").split()
    print(
        f"{args.site} {args.transport}: {args.profile} on {node} {port}, delay {delay} ms, jitter {jitter} ms, loss {loss}%"
    )
    return 0


def cmd_qos(args: argparse.Namespace) -> int:
    lab = _lab(args)
    if isinstance(lab, int):
        return lab
    sites = [s for s in args.sites.split(",") if s]
    try:
        lab.qos(args.mode, sites)
    except ValueError as exc:
        print(f"sdwan lab qos: {exc}", file=sys.stderr)
        return 3
    except (DockerError, LabError) as exc:
        print(f"sdwan lab qos: {exc}", file=sys.stderr)
        return 2
    print(f"qos {args.mode}: {', '.join(sites)}")
    return 0


def cmd_push_intent(args: argparse.Namespace) -> int:
    """Lint and publish, like `make push`. Doesn't need the lab running."""
    try:
        it = publish_intent(args.file)
    except IntentError as exc:
        _problems(args.file, exc.problems)
        return 3
    except OSError as exc:
        print(f"sdwan lab push-intent: {exc}", file=sys.stderr)
        return 2
    print(f"published {args.file} (policy {it.policy()['version']}) to {CTL_DIR / 'intent.yaml'}")
    return 0


def cmd_scenarios(args: argparse.Namespace) -> int:
    lab = _lab(args, need_running=False)
    if isinstance(lab, int):
        return lab
    only = [i for i in (args.only or "").split(",") if i]
    try:
        chosen = select(load(SCENARIOS, lab.intent, lab.nodes), args.group, only)
    except ScenarioError as exc:
        _problems(SCENARIOS, exc.problems)
        return 3
    if not chosen:
        print(f"sdwan lab scenarios: no scenarios in group {args.group}", file=sys.stderr)
        return 3
    lab = _running(lab)
    if isinstance(lab, int):
        return lab
    outcomes = Runner(lab, args.intent).run(chosen)
    try:
        md, js = report.write(outcomes, ",".join(only) if only else args.group, args.report)
    except OSError as exc:
        print(f"sdwan lab scenarios: can't write the report: {exc}", file=sys.stderr)
        return 2
    passed = sum(o.ok for o in outcomes)
    print(f"{passed} of {len(outcomes)} passed; report in {md} and {js}")
    return 0 if passed == len(outcomes) else 1
