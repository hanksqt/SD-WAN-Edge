"""The lab driver. Every labctl step goes through a `Lab`, so tests swap in a FakeLab.

Node names and management addresses come from the Containerlab topology, numbers
from the intent. Docker is injected (`docker.py` by default).
"""

from __future__ import annotations

import json
import os
import shlex
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

import yaml

from ..intent import METRICS_PORT, VOIP_METRICS_PORT, Intent, load
from . import docker
from .impair import impair_cmd

HOST_SUFFIX = "-host"  # br1's LAN host is br1-host
HOST_TRUNK = "eth1"  # the host side of the 802.1Q trunk
DATA_ZONE, VOICE_ZONE = "data", "voice"
SERVER_ZONE = "servers"  # dc-srv sits on the hub's servers LAN
READY_FILE = "/tmp/ready"
DC_SRV_PAGE = "dc-srv"  # what dc-srv's http.server returns (lab/nodes/dcsrv/start.sh)
DC_SRV = "dc-srv"  # the node running the VoIP receiver
CTL_DIR = Path("build/ctl")  # the controller reads build/ctl/intent.yaml (make push)
QOS_SH = "bash /lab/conf/qos.sh"
QOS_MODES = ("on", "fifo", "off")
HTTP_TIMEOUT = 3.0

Exec = Callable[..., tuple[int, str, str]]
Http = Callable[[str, str], tuple[int, bytes]]


def http_call(method: str, url: str) -> tuple[int, bytes]:
    """(status, body). Ignores proxy settings: the lab's addresses are local.
    Raises OSError (URLError, timeout) when nothing answers."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, method=method), timeout=HTTP_TIMEOUT) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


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
        http: Http = http_call,
        container: Callable[[str, str], None] = docker.container,
        ctl_dir: Path = CTL_DIR,
    ):
        self.intent = intent
        nodes = topology["topology"]["nodes"]
        self.nodes: list[str] = list(nodes)
        self.mgmt: dict[str, str] = {n: v.get("mgmt-ipv4", "") for n, v in nodes.items()}
        self.env: dict[str, dict] = {n: v.get("env") or {} for n, v in nodes.items()}
        self._exec, self._exec_bg, self._running = exec_, exec_bg, running
        self._http, self._container, self.ctl_dir = http, container, Path(ctl_dir)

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

    def agents_enabled(self) -> bool:
        """Every edge starts its agent (LAB_AGENT "1" in the topology)."""
        return all(str(self.env.get(e, {}).get("LAB_AGENT", "0")) == "1" for e in self.edges)

    # ---- HTTP: agent /state and the VoIP receiver ----------------------------------------
    def _request(self, method: str, url: str) -> tuple[int, bytes]:
        try:
            return self._http(method, url)
        except OSError as exc:
            raise LabError(f"{method} {url}: {exc}") from exc

    def _json(self, url: str, status: int, body: bytes) -> dict:
        if status != 200:
            raise LabError(f"GET {url}: HTTP {status}")
        try:
            data = json.loads(body)
        except ValueError as exc:
            raise LabError(f"GET {url}: not JSON") from exc
        if not isinstance(data, dict):
            raise LabError(f"GET {url}: not a JSON object")
        return data

    def state(self, site: str) -> dict:
        """The edge agent's /state. Raises LabError when the agent doesn't answer."""
        url = f"http://{self.mgmt[site]}:{METRICS_PORT}/state"
        return self._json(url, *self._request("GET", url))

    def _voip_url(self, stream: int) -> str:
        return f"http://{self.mgmt[DC_SRV]}:{VOIP_METRICS_PORT}/streams/{int(stream)}"

    def voip_reset(self, stream: int) -> None:
        url = self._voip_url(stream)
        status, _ = self._request("DELETE", url)
        if status not in (200, 404):  # 404: nothing to forget
            raise LabError(f"DELETE {url}: HTTP {status}")

    def voip_stats(self, stream: int) -> dict | None:
        """The stream's stats, or None if the receiver never saw it."""
        url = self._voip_url(stream)
        status, body = self._request("GET", url)
        return None if status == 404 else self._json(url, status, body)

    # ---- Impairments, QoS, intent, containers ----------------------------------------
    def _run(self, node: str, cmd: str, timeout: float = 30) -> str:
        rc, out, err = self.exec(node, cmd, timeout=timeout)
        if rc != 0:
            raise LabError(f"{node}: `{cmd}` failed (rc {rc}): {(err or out).strip()}")
        return out

    def impair(self, site: str, transport: str, profile: str) -> None:
        """Raises ValueError for an unknown site, transport or profile."""
        node, cmd = impair_cmd(self.intent, site, transport, profile)
        self._run(node, cmd)

    def clear(self, site: str | None = None, transport: str | None = None) -> None:
        """Baseline on one port, one site's ports, one transport's ports, or all of them."""
        T = self.intent.data["transports"]
        for t in [transport] if transport else self.intent.transports:
            for s in [site] if site else list(T[t]["isp"]["ports"]):
                self.impair(s, t, "baseline")

    def qos(self, mode: str, sites: list[str]) -> None:
        if mode not in QOS_MODES:
            raise ValueError(f"unknown QoS mode {mode} (known: {', '.join(QOS_MODES)})")
        for s in sites:
            if s not in self.edges:
                raise ValueError(f"{s} is not an edge")
            self._run(s, f"{QOS_SH} {mode}")

    def push_intent(self, path: str | Path, lint: bool = True) -> None:
        publish_intent(path, self.ctl_dir, lint)

    def docker(self, cmd: str, node: str) -> None:
        """`docker pause` or `unpause` a node."""
        if node not in self.nodes:
            raise ValueError(f"unknown node {node}")
        self._container(cmd, node)

    # ---- Logs: only what a scenario wrote ------------------------------------------
    def log_offset(self, node: str, file: str) -> int:
        """The file's size now (0 if it doesn't exist yet)."""
        out = self._run(node, f"stat -c %s {shlex.quote(file)} 2>/dev/null || echo 0")
        try:
            return int(out.strip())
        except ValueError as exc:
            raise LabError(f"{node}: size of {file}: {out.strip()!r}") from exc

    def log_since(self, node: str, file: str, offset: int) -> str:
        """What was written to the file after `offset` bytes."""
        return self.exec(node, f"tail -c +{int(offset) + 1} {shlex.quote(file)} 2>/dev/null")[1]


def publish_intent(path: str | Path, ctl_dir: str | Path = CTL_DIR, lint: bool = True) -> Intent | None:
    """Lint `path` (IntentError if it's bad), then publish it to the controller atomically,
    the same as `make push FILE=path`. Returns the linted intent.

    lint=False publishes the file as it is: B03 pushes a broken intent on purpose, to
    prove the controller's own lint keeps the last good policy (W44)."""
    it = load(path) if lint else None
    ctl_dir = Path(ctl_dir)
    ctl_dir.mkdir(parents=True, exist_ok=True)
    tmp = ctl_dir / "intent.yaml.tmp"
    tmp.write_bytes(Path(path).read_bytes())
    os.replace(tmp, ctl_dir / "intent.yaml")
    return it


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
