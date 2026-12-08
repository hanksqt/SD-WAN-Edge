"""The only place labctl talks to Docker. Everything else gets these injected."""

from __future__ import annotations

import subprocess

PREFIX = "clab-sdwan-"  # Containerlab names containers clab-<lab>-<node>


class DockerError(RuntimeError):
    """Docker itself failed (not installed, daemon down): a runtime error, exit 2."""


def _docker(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError as exc:
        raise DockerError("docker is not installed or not on PATH") from exc


def node_exec(node: str, cmd: str, timeout: float = 30) -> tuple[int, str, str]:
    """Run `cmd` with bash in clab-sdwan-<node>. A timeout gives rc 124, like timeout(1)."""
    try:
        r = _docker(["exec", f"{PREFIX}{node}", "bash", "-lc", cmd], timeout)
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        return 124, out, f"timed out after {timeout}s"
    return r.returncode, r.stdout, r.stderr


def node_exec_bg(node: str, cmd: str) -> None:
    """Start `cmd` detached in clab-sdwan-<node> and return at once."""
    r = _docker(["exec", "-d", f"{PREFIX}{node}", "bash", "-lc", cmd], 30)
    if r.returncode != 0:
        raise DockerError(f"docker exec -d {PREFIX}{node} failed: {r.stderr.strip()}")


def running(timeout: float = 30) -> set[str]:
    """Lab nodes whose containers are running, without the prefix."""
    r = _docker(["ps", "--format", "{{.Names}}"], timeout)
    if r.returncode != 0:
        raise DockerError(f"docker ps failed: {r.stderr.strip()}")
    return {n[len(PREFIX) :] for n in r.stdout.split() if n.startswith(PREFIX)}


CONTAINER_CMDS = ("pause", "unpause")
ALREADY = ("is already paused", "is not paused")  # rc 1, but the container is where we wanted it


def container(cmd: str, node: str, timeout: float = 30) -> None:
    """`docker pause` or `docker unpause` clab-sdwan-<node>. Already there counts as done."""
    if cmd not in CONTAINER_CMDS:
        raise ValueError(f"docker {cmd}: only {' and '.join(CONTAINER_CMDS)}")
    r = _docker([cmd, f"{PREFIX}{node}"], timeout)
    if r.returncode != 0 and not any(a in r.stderr for a in ALREADY):
        raise DockerError(f"docker {cmd} {PREFIX}{node} failed: {r.stderr.strip()}")
