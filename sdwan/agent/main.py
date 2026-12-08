"""The edge agent: probes every tunnel, decides each class's path every round, programs
the class tables, and reports /state and /metrics (PROJECT_SPEC.md phase 9).

The decision round (`tick`) and `snapshot` are pure apart from the injected route
runner, clocks and decision-log writer, so tests drive them with windows filled by hand.
"""

from __future__ import annotations

import http.client
import json
import logging
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .decide import ClassState, Sla, decide
from .ike import list_sas
from .metrics import serve
from .policy import PolicyStore, client_context, fetch
from .probe import ProbeTracker, run_prober, run_responder
from .routes import RouteError, RouteProgrammer
from .stats import ProbeWindow

log = logging.getLogger("sdwan.agent")
IKE_POLL_S = 5.0
FAST_POLL_S = 0.1  # between full rounds, a down-only round: a dead path is left at once


def _rounded(stats: dict) -> dict:
    return {k: round(v, 2) if isinstance(v, float) else v for k, v in stats.items()}


def append_line(path: str) -> Callable[[str], None]:
    """A decision-log writer: one JSON line per change, appended (the directory is created)."""

    def write(line: str) -> None:
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a") as f:
                f.write(line + "\n")
        except OSError as exc:
            log.warning("decision log %s: %s", path, exc)

    return write


class Agent:
    def __init__(
        self,
        cfg: dict,
        run: Callable[..., subprocess.CompletedProcess] | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        write_log: Callable[[str], None] | None = None,
        store: PolicyStore | None = None,
        fetch_policy: Callable = fetch,
        tls: Callable = client_context,
    ):
        """Raises KeyError for a config missing a key and ValueError for a bad bootstrap policy."""
        self.cfg, self.clock, self.wall = cfg, clock, wall
        self.site = cfg["site"]
        self.peers: dict = cfg["peers"]
        self.classes = sorted(cfg["classes"], key=lambda c: cfg["classes"][c]["mark"])  # intent order
        self.tunnels = {
            peer: sorted(pc["tunnels"], key=lambda t: pc["tunnels"][t]["key"])
            for peer, pc in self.peers.items()
        }
        self.transports = sorted({t for ts in self.tunnels.values() for t in ts})
        self.conns = [self.peers[p]["tunnels"][t]["ike"] for p in self.peers for t in self.tunnels[p]]
        p, d = cfg["probe"], cfg["decision"]
        self.windows = {
            (peer, t): ProbeWindow(p["window"], p["down_after"])
            for peer in self.peers
            for t in self.tunnels[peer]
        }
        self.trackers = {
            (peer, t): ProbeTracker(self.peers[peer]["tunnels"][t]["key"], w, p["timeout_ms"] * 1_000_000)
            for (peer, t), w in self.windows.items()
        }
        self.warmup_s, self.violation_evals, self.preempt_hold_s = (
            d["warmup_s"],
            d["violation_evals"],
            d["preempt_hold_s"],
        )
        self.routes = RouteProgrammer(run) if run else RouteProgrammer()
        self.store = store or PolicyStore(
            cfg["policy"], self.classes, self.transports, cfg["controller"]["cache"], self.site
        )
        self.write_log = write_log or append_line(cfg["decision_log"])
        keys = [(peer, c) for peer in self.peers for c in self.classes]
        self.class_state = {k: ClassState() for k in keys}
        self.reasons = dict.fromkeys(keys, "warmup")
        self.switches = dict.fromkeys(keys, 0)
        self.ike: dict = {}
        self.controller_ok = False
        self._ctl_logged: bool | None = None  # reachability last logged: None before the first poll
        self.etag: str | None = None
        self._fetch, self._tls = fetch_policy, tls
        self.started = clock()
        self._lock = threading.Lock()

    # ---- One decision round -------------------------------------------------------------
    def tick(self, now: float, down_only: bool = False) -> list[dict]:
        """Decide every class toward every peer; program the routes that changed.
        Returns the decision-log entries written (one per change).

        down_only: only the classes whose current path is down (the run loop calls it
        every 100 ms). Leaving a dead path doesn't need hysteresis, so it needn't wait
        for the next full round; classes on a path that is up aren't evaluated, so
        brownout violations are still counted once per full round."""
        if now - self.started < self.warmup_s:
            return []  # the bootstrap routes from network.sh carry traffic meanwhile
        policy = self.store.current()
        entries = []
        with self._lock:
            for peer, pc in self.peers.items():
                stats = {t: self.windows[peer, t].stats() for t in self.tunnels[peer]}
                for c in self.classes:
                    cp, st = policy["classes"][c], self.class_state[peer, c]
                    if down_only and (st.current is None or stats[st.current].up):
                        continue
                    saved = (st.current, st.violations)
                    dec = decide(
                        cp["prefer"],
                        Sla(**cp["sla"]),
                        stats,
                        st,
                        now,
                        self.violation_evals,
                        self.preempt_hold_s,
                    )
                    if dec.changed:
                        dev = pc["tunnels"][dec.path]["dev"] if dec.path else None
                        try:
                            self.routes.apply(self.cfg["classes"][c]["table"], pc["prefixes"], dev)
                        except RouteError as exc:
                            log.warning("%s %s toward %s: %s (retrying next round)", c, dec.path, peer, exc)
                            st.current, st.violations = saved
                            self.reasons[peer, c] = "route_error"
                            continue
                        if saved[0] is not None and dec.path is not None:
                            self.switches[peer, c] += 1
                        entries.append({
                            "ts": round(self.wall(), 3), "site": self.site, "peer": peer, "class": c,
                            "from": saved[0], "to": dec.path, "reason": dec.reason, "policy": policy["version"],
                            "stats": {t: _rounded(s.as_dict()) for t, s in stats.items()},
                        })  # fmt: skip
                    self.reasons[peer, c] = dec.reason
        for e in entries:
            log.info("%s toward %s: %s -> %s (%s)", e["class"], e["peer"], e["from"], e["to"], e["reason"])
            self.write_log(json.dumps(e, sort_keys=True))
        return entries

    def snapshot(self) -> dict:
        """What /state returns."""
        with self._lock:
            paths = {
                peer: {t: _rounded(self.windows[peer, t].stats().as_dict()) for t in self.tunnels[peer]}
                for peer in self.peers
            }
            classes = {
                peer: {
                    c: {
                        "path": self.class_state[peer, c].current,
                        "reason": self.reasons[peer, c],
                        "switches": self.switches[peer, c],
                    }
                    for c in self.classes
                }
                for peer in self.peers
            }
            ike = dict(self.ike)
        return {
            "site": self.site,
            "time": round(self.wall(), 3),
            "transports": self.transports,
            "paths": paths,
            "classes": classes,
            "ike": {conn: ike.get(conn, {"ike": "none", "children": {}}) for conn in self.conns},
            "policy": {
                "version": self.store.version,
                "source": self.store.source,
                "controller_ok": self.controller_ok,
            },
        }

    def poll_ike(self, run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> None:
        try:
            sas = list_sas(run)
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.warning("IKE poll: %s", exc)  # keep the last known state
            return
        with self._lock:
            self.ike = sas

    def poll_controller(self) -> None:
        """One policy poll (phase 10). Any HTTP answer means the controller is reachable; only
        a valid 200 changes the policy. Connection, TLS and timeout errors keep the current one
        (W44: the controller isn't in the forwarding path)."""
        c = self.cfg["controller"]
        try:
            ctx = self._tls(c["ca"], c["cert"], c["key"])  # rebuilt every poll: certs can be re-staged
            status, body, etag = self._fetch(c["url"], ctx, self.etag)
        except (OSError, http.client.HTTPException) as exc:  # ssl.SSLError and URLError are OSErrors
            self._reachable(False, f"controller unreachable, keeping policy {self.store.version}: {exc}")
            return
        self._reachable(True, "controller reachable")
        if status == 304:
            return
        if status != 200:
            log.warning("controller answered HTTP %d", status)
            return
        try:
            body = json.loads(body)
        except ValueError:
            body = None
        before = self.store.version
        if self.store.offer(body):
            self.etag = etag
            if self.store.version != before:
                log.info("policy %s from the controller (was %s)", self.store.version, before)
        else:
            log.warning("controller policy rejected, keeping %s: %s", before, self.store.last_error)

    def _reachable(self, ok: bool, msg: str) -> None:
        """Set controller_ok, logging only when it changes (polls run every 10 s)."""
        self.controller_ok = ok
        if self._ctl_logged is not ok:
            (log.info if ok else log.warning)(msg)
            self._ctl_logged = ok

    # ---- Threads ------------------------------------------------------------------------
    def run(self, stop: threading.Event) -> None:
        """Probers, the responder, the IKE poller and the metrics server, then the decision
        loop until `stop` is set. Raises OSError if the metrics port can't be bound."""
        p, m = self.cfg["probe"], self.cfg["metrics"]
        threads = [threading.Thread(target=run_responder, args=(p["port"], p["tos"], stop), name="responder")]
        for (peer, t), tracker in self.trackers.items():
            tc = self.peers[peer]["tunnels"][t]
            args = (tracker, tc["local"], tc["remote"], p["port"], p["interval_ms"], p["tos"], stop)
            threads.append(threading.Thread(target=run_prober, args=args, name=f"probe-{peer}-{t}"))
        threads.append(threading.Thread(target=self._ike_loop, args=(stop,), name="ike"))
        threads.append(threading.Thread(target=self._controller_loop, args=(stop,), name="controller"))
        server = serve(m["host"], m["port"], self.snapshot)
        for th in threads:
            th.daemon = True
            th.start()
        log.info(
            "agent for %s up: %d tunnels, policy %s (%s)",
            self.site,
            len(self.trackers),
            self.store.version,
            self.store.source,
        )
        interval = self.cfg["decision"]["interval_ms"] / 1000
        next_full = self.clock()
        try:
            while not stop.is_set():
                now = self.clock()
                full = now >= next_full
                try:
                    self.tick(now, down_only=not full)
                except Exception:  # one bad round must not stop the edge from steering
                    log.exception("decision round failed")
                if full:
                    next_full += interval
                stop.wait(max(0.0, min(FAST_POLL_S, next_full - self.clock())))
        finally:
            server.shutdown()

    def _controller_loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.poll_controller()
            except Exception:  # never let the poller die: the edge would stop hearing about policy
                log.exception("policy poll failed")
            stop.wait(self.cfg["controller"]["poll_s"])

    def _ike_loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.poll_ike()
            stop.wait(IKE_POLL_S)


def run_agent(config: str) -> int:
    """`sdwan agent --config F`. 0 after SIGTERM, 2 on a runtime error, 3 for a bad config."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    try:
        cfg = json.loads(Path(config).read_text())
        agent = Agent(cfg)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"sdwan agent: {config}: {exc!r}", file=sys.stderr)
        return 3
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    try:
        agent.run(stop)
    except OSError as exc:
        print(f"sdwan agent: {exc}", file=sys.stderr)
        return 2
    return 0
