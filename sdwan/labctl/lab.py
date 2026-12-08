"""The lab driver. Every labctl step goes through a `Lab`, so tests swap in a FakeLab.

Node names and management addresses come from the Containerlab topology, numbers
from the intent. Docker is injected (`docker.py` by default).
"""

from __future__ import annotations

import shlex
import threading
import time
from collections.abc import Callable
from pathlib import Path

import yaml

from ..intent import Intent, load
from . import docker

HOST_SUFFIX = "-host"  # br1's LAN host is br1-host
HOST_TRUNK = "eth1"  # the host side of the 802.1Q trunk
DATA_ZONE, VOICE_ZONE = "data", "voice"
SERVER_ZONE = "servers"  # dc-srv sits on the hub's servers LAN
READY_FILE = "/tmp/ready"
DC_SRV_PAGE = "dc-srv"  # what dc-srv's http.server returns (lab/nodes/dcsrv/start.sh)

Exec = Callable[..., tuple[int, str, str]]


class LabError(RuntimeError):
    """The lab can't be driven (not deployed, Docker missing): exit 2."""


class Lab:
    def __init__(
        self,
        intent: Intent,
        topology: dict,
        exec_: Exec = docker.node_exec,
        exec_bg: Callable[[str, str], None] = docker.node_exec_bg,
        running: Callable[[], set[str]] = docker.running,
    ):
        self.intent = intent
        nodes = topology["topology"]["nodes"]
        self.nodes: list[str] = list(nodes)
        self.mgmt: dict[str, str] = {n: v.get("mgmt-ipv4", "") for n, v in nodes.items()}
        self._exec, self._exec_bg, self._running = exec_, exec_bg, running

    @classmethod
    def from_files(cls, intent_path: str | Path, topo_path: str | Path = "sdwan.clab.yml") -> Lab:
        """Raises IntentError for a bad intent, and OSError, ValueError or YAMLError for a bad topology."""
        it = load(intent_path)
        topo = yaml.safe_load(Path(topo_path).read_text())
        try:
            nodes_ok = isinstance(topo["topology"]["nodes"], dict)
        except (KeyError, TypeError):
            nodes_ok = False
        if not nodes_ok:
            raise ValueError(f"{topo_path}: not a Containerlab topology with topology.nodes")
        return cls(it, topo)

    # ---- roles -------------------------------------------------------------------
    @property
    def edges(self) -> list[str]:
        return list(self.intent.sites)

    @property
    def isps(self) -> list[str]:
        T = self.intent.data["transports"]
        return list(dict.fromkeys(T[t]["isp"]["node"] for t in self.intent.transports))

    def host_of(self, site: str) -> str:
        return f"{site}{HOST_SUFFIX}"

    def host_vlan_if(self, site: str, zone: str) -> str:
        """The host's VLAN interface for that zone, e.g. eth1.20."""
        for lan in self.intent.site(site)["lans"]:
            if lan["zone"] == zone:
                return f"{HOST_TRUNK}.{lan['vlan']}"
        raise ValueError(f"{site} has no LAN in zone {zone}")

    # ---- Docker --------------------------------------------------------------------
    def exec(self, node: str, cmd: str, timeout: float = 30) -> tuple[int, str, str]:
        return self._exec(node, cmd, timeout=timeout)

    def exec_bg(self, node: str, cmd: str) -> None:
        self._exec_bg(node, cmd)

    def running(self) -> set[str]:
        return self._running()

    def ready(self, node: str) -> bool:
        return self.exec(node, f"test -f {READY_FILE}", timeout=10)[0] == 0

    def capture(
        self, node: str, iface: str, filt: str, seconds: int, while_: tuple[str, str] | None = None
    ) -> int:
        """Packets tcpdump sees on `iface` for `seconds`, optionally while `while_` = (node, cmd) runs.
        Counts non-empty lines: tcpdump prints a bare newline on exit."""
        cmd = f"timeout {seconds} tcpdump -nni {shlex.quote(iface)} -l {shlex.quote(filt)} 2>/dev/null | grep -c ."
        box: dict[str, tuple[int, str, str]] = {}
        t = threading.Thread(target=lambda: box.update(r=self.exec(node, cmd, timeout=seconds + 15)))
        t.start()
        if while_ is not None:
            time.sleep(1)  # let tcpdump attach first
            self.exec(while_[0], while_[1], timeout=seconds + 15)
        t.join()
        _rc, out, err = box["r"]
        try:
            return int(out.strip())
        except ValueError as exc:
            raise LabError(f"capture on {node} {iface} failed: {err.strip() or out.strip()}") from exc


def wait_ready(
    lab: Lab,
    timeout: float,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    poll: float = 1.0,
) -> list[str]:
    """Poll every node's ready file. Returns the nodes still not ready ([] means all are)."""
    deadline = clock() + timeout
    pending = list(lab.nodes)
    while True:
        pending = [n for n in pending if not lab.ready(n)]
        if not pending or clock() >= deadline:
            return pending
        sleep(poll)
