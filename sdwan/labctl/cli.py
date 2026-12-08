"""`sdwan lab ...` command handlers. Exit codes: 0 ok, 1 checks failed, 2 runtime error, 3 bad input."""

from __future__ import annotations

import argparse
import sys

import yaml

from ..intent import IntentError
from .checks import CHECKS
from .docker import DockerError
from .lab import Lab, LabError, wait_ready

TOPOLOGY = "sdwan.clab.yml"


def _lab(args: argparse.Namespace) -> Lab | int:
    """A Lab for a running lab, or the exit code to return."""
    try:
        lab = Lab.from_files(args.intent, getattr(args, "topology", TOPOLOGY))
    except IntentError as exc:
        for p in exc.problems:
            print(f"{args.intent}: {p}", file=sys.stderr)
        return 3
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"sdwan lab: {exc}", file=sys.stderr)
        return 3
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
