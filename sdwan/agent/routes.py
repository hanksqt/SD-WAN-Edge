"""Programs one class table's routes toward a peer (`ip route replace` or `del`)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable

NO_SUCH_ROUTE = "No such process"  # what `ip route del` says when the route isn't there (W32)


class RouteError(RuntimeError):
    pass


def _run(argv: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=5, check=False, **kw)


class RouteProgrammer:
    def __init__(self, run: Callable[..., subprocess.CompletedProcess] = _run):
        self.run = run

    def apply(self, table: int, prefixes: list[str], dev: str | None) -> None:
        """Every prefix via `dev` in `table`, or deleted from it (dev None: fail closed,
        the lookup falls through to main's blackhole). Raises RouteError on any failure."""
        for prefix in prefixes:
            if dev is not None:
                argv = ["ip", "route", "replace", prefix, "dev", dev, "table", str(table)]
            else:
                argv = ["ip", "route", "del", prefix, "table", str(table)]
            try:
                r = self.run(argv)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise RouteError(f"{' '.join(argv)}: {exc}") from exc
            if r.returncode != 0 and not (dev is None and NO_SUCH_ROUTE in r.stderr):
                raise RouteError(f"{' '.join(argv)}: {r.stderr.strip() or f'exit {r.returncode}'}")
