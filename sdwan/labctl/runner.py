"""Run scenarios against a Lab (PROJECT_SPEC.md phase 8, runner rules).

Every step reads the lab through `Lab` and time through an injected clock and sleep,
so tests drive whole scenarios with a FakeLab and a fake clock.
"""

from __future__ import annotations

import random
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..agent.ike import LIST_SAS, parse_list_sas
from ..intent import IPERF_PORT, IntentError
from .checks import counter_cmd, lan_probe, nft_counter_packets, route_dev
from .docker import DockerError
from .lab import DATA_ZONE, SERVER_ZONE, VOICE_ZONE, Lab, LabError
from .scenarios import MARKS, Scenario, Step

POLL = 0.1  # wait_* steps poll every 100 ms
RESET_TIMEOUT = 45  # every class back on its preferred path before a scenario
VOIP_SETTLE = 1.5  # after the sender's last packet, before reading the receiver
IPERF_START_S = 3.0  # an iperf3 client has its data connection well within this
HOST_TIMEOUT = 300
CTL = "ctl"  # unpaused before every scenario

# A step that fails for one of these fails its scenario; anything else is a bug and propagates.
STEP_ERRORS = (LabError, DockerError, IntentError, ValueError, OSError)


class StepFailed(Exception):
    pass


@dataclass
class Outcome:
    id: str
    title: str
    group: str
    ok: bool
    duration_s: float
    records: dict = field(default_factory=dict)
    failure: str = ""  # the first failing step, or why the scenario couldn't start
    cleanup_failure: str = ""


@dataclass
class Ctx:
    start: float
    marks: dict[str, float] = field(default_factory=dict)
    records: dict = field(default_factory=dict)
    voip_end: dict[int, float] = field(default_factory=dict)
    switches: dict[tuple[str, str, str], int] = field(default_factory=dict)
    log_offsets: dict[tuple[str, str], int] = field(default_factory=dict)

    def since(self, args: dict) -> float:
        """The mark `since` names, else the latest impair, clear or push_intent, else the start."""
        if "since" in args:
            if args["since"] not in self.marks:
                raise StepFailed(f"no {args['since']} mark yet")
            return self.marks[args["since"]]
        return max([self.marks[m] for m in MARKS if m in self.marks], default=self.start)


def run_host(cmd: str) -> int:
    """A `host` step: a shell command on the laptop, from the repo root (the CLI's cwd)."""
    try:
        return subprocess.run(cmd, shell=True, timeout=HOST_TIMEOUT, check=False).returncode
    except subprocess.TimeoutExpired:
        return 124


class Runner:
    def __init__(
        self,
        lab: Lab,
        intent_path: str | Path,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        host: Callable[[str], int] = run_host,
        say: Callable[[str], None] = print,
        poll: float = POLL,
    ):
        self.lab, self.intent_path = lab, Path(intent_path)
        self.clock, self.sleep, self.host, self.say, self.poll = clock, sleep, host, say, poll
        self.pushed_other = False  # an intent other than intent_path is published
        self.last: Outcome | None = None

    # ---- Scenarios ---------------------------------------------------------------------
    def run(self, scenarios: list[Scenario]) -> list[Outcome]:
        outcomes = []
        try:
            for sc in scenarios:
                o = self.run_one(sc)
                outcomes.append(o)
                self.say(f"{'PASS' if o.ok else 'FAIL'}  {o.id}  {o.title}  ({o.duration_s:.1f}s)")
                if o.failure:
                    self.say(f"      {o.failure}")
                if o.cleanup_failure:
                    self.say(f"      cleanup: {o.cleanup_failure}")
        finally:
            self.restore()
        return outcomes

    def run_one(self, sc: Scenario) -> Outcome:
        t0 = self.clock()
        out = Outcome(sc.id, sc.title, sc.group, ok=False, duration_s=0.0)
        keep, phase = sc.keep_state_from, "start"
        try:
            if keep and not (self.last and self.last.id == keep and self.last.ok):
                raise StepFailed(f"needs {keep} to pass just before it in this run")
            if not keep:
                phase = "reset"
                self.reset()
                phase = "start"
            ctx = Ctx(start=self.clock())
            for s in [*sc.steps, *sc.cleanup]:
                if s.kind == "wait_log":
                    key = (s.args["node"], s.args["file"])
                    ctx.log_offsets[key] = self.lab.log_offset(*key)
        except (StepFailed, *STEP_ERRORS) as exc:
            out.failure = f"{phase}: {exc}"
            ctx = None
        if ctx is not None:
            out.failure = self._steps(sc.steps, ctx, "step")
            out.records = ctx.records
        out.cleanup_failure = self._steps(
            sc.cleanup, ctx or Ctx(start=self.clock()), "cleanup", keep_going=True
        )
        out.ok = not out.failure and not out.cleanup_failure
        out.duration_s = round(self.clock() - t0, 1)
        self.last = out
        return out

    def _steps(self, steps: list[Step], ctx: Ctx, label: str, keep_going: bool = False) -> str:
        """Run steps in order. Returns the first failure ("" if none). A failed step stops
        the rest unless keep_going (cleanup always runs every step)."""
        first = ""
        for i, s in enumerate(steps, 1):
            try:
                getattr(self, f"_{s.kind}")(s.args, ctx)
            except (StepFailed, *STEP_ERRORS) as exc:
                first = first or f"{label} {i} {s.kind}: {exc}"
                if not keep_going:
                    break
        return first

    def reset(self) -> None:
        """Rule 1: baseline everywhere, QoS on, the default intent, ctl unpaused, and every
        class on its preferred path (when the agents run)."""
        lab = self.lab
        lab.clear()
        lab.qos("on", lab.edges)
        if self.pushed_other:
            lab.push_intent(self.intent_path)
            self.pushed_other = False
        lab.docker("unpause", CTL)
        if lab.agents_enabled():
            self._wait({"timeout": RESET_TIMEOUT}, Ctx(start=self.clock()), self._all_preferred)

    def restore(self) -> None:
        """After the run: clear impairments, unpause ctl, republish the default intent.
        Best effort: a failure here is reported, not raised."""
        try:
            self.lab.clear()
            self.lab.docker("unpause", CTL)
            if self.pushed_other:
                self.lab.push_intent(self.intent_path)
                self.pushed_other = False
        except STEP_ERRORS as exc:
            self.say(f"restore after the run failed: {exc}")

    def _all_preferred(self) -> tuple[bool, str]:
        it, A = self.lab.intent, self.lab.intent.data["app_classes"]
        off = []
        for site in self.lab.edges:
            st = self.lab.state(site)
            for peer in it.peers_of(site):
                for c in it.classes:
                    path = _class(st, site, peer, c).get("path")
                    if path != A[c]["prefer"][0]:
                        off.append(f"{site}/{peer}/{c} on {path}")
        return not off, "not on the preferred path: " + ", ".join(off)

    # ---- Waiting -----------------------------------------------------------------------
    def _wait(self, args: dict, ctx: Ctx, probe: Callable[[], tuple[bool, str]]) -> None:
        """Poll `probe` until it's done, within args.timeout. `min` and `record` are measured
        from the `since` mark. A LabError (agent not answering) or StepFailed (class not
        reported yet) while polling just means "not yet"."""
        since = ctx.since(args)
        deadline = self.clock() + args["timeout"]
        last = ""
        while True:
            try:
                done, last = probe()
            except (LabError, StepFailed) as exc:
                done, last = False, str(exc)
            now = self.clock()
            if done:
                took = round(now - since, 2)
                if "record" in args:
                    ctx.records[args["record"]] = took
                if took < args.get("min", 0):
                    raise StepFailed(f"after {took}s, sooner than the {args['min']}s minimum")
                return
            if now >= deadline:
                raise StepFailed(f"not within {args['timeout']}s: {last}")
            self.sleep(self.poll)

    def _class_probe(self, a: dict) -> Callable[[], tuple[bool, str]]:
        def probe():
            info = _class(self.lab.state(a["site"]), a["site"], a["peer"], a["class"])
            path, reason = info.get("path"), str(info.get("reason", ""))
            ok = path == a["path"] and ("reason" not in a or a["reason"] in reason)
            return ok, f"{a['class']} on {path} ({reason})"

        return probe

    # ---- Steps: one method per step type, named _<type> -----------------------------------
    def _exec(self, a, ctx):
        rc, out, err = self.lab.exec(a["node"], a["cmd"])
        want = a.get("expect_rc", 0)
        if rc != want:
            raise StepFailed(f"rc {rc}, want {want}: {_tail(err or out)}")
        if "expect_out" in a and not re.search(a["expect_out"], out):
            raise StepFailed(f"output doesn't match {a['expect_out']!r}: {_tail(out)}")
        if "expect_not" in a and re.search(a["expect_not"], out):
            raise StepFailed(f"output matches {a['expect_not']!r}: {_tail(out)}")
        if "expect_count" in a:
            n = len(re.findall(a["expect_count"]["regex"], out))
            if n < a["expect_count"]["min"]:
                raise StepFailed(
                    f"{n} matches of {a['expect_count']['regex']!r}, want {a['expect_count']['min']}"
                )

    def _wait_ike(self, a, ctx):
        def probe():
            rc, out, err = self.lab.exec(a["node"], " ".join(LIST_SAS))
            if rc != 0:
                raise LabError(f"swanctl: {_tail(err)}")
            sas = parse_list_sas(out)
            states = {c: sas.get(c, {}).get("ike", "none") for c in a["conns"]}
            up = [s == "ESTABLISHED" for s in states.values()]
            done = all(up) if a["state"] == "ESTABLISHED" else not any(up)
            return done, ", ".join(f"{c} {s}" for c, s in states.items())

        self._wait(a, ctx, probe)

    def _capture(self, a, ctx):
        w = a.get("while")
        n = self.lab.capture(
            a["node"], a["iface"], a["filter"], a["seconds"], (w["node"], w["cmd"]) if w else None
        )
        if n < a.get("min", 0) or ("max" in a and n > a["max"]):
            raise StepFailed(f"{n} packets, want {a.get('min', 0)} to {a.get('max', 'any')}")

    def _voip_start(self, a, ctx):
        it = self.lab.intent
        self.lab.voip_reset(a["stream"])
        cmd = (
            f"sdwan voip send --src {it.host(a['from'], VOICE_ZONE)} --dst {it.host(it.hub, SERVER_ZONE)}"
            f" --stream {a['stream']} --duration {a['seconds']}"
        )
        self.lab.exec_bg(self.lab.host_of(a["from"]), cmd)
        ctx.voip_end[a["stream"]] = self.clock() + a["seconds"]

    def _voip_check(self, a, ctx):
        left = ctx.voip_end[a["stream"]] + VOIP_SETTLE - self.clock()
        if left > 0:
            self.sleep(left)
        st = self.lab.voip_stats(a["stream"])
        if not st or not st.get("received"):
            raise StepFailed(f"the receiver saw nothing from stream {a['stream']}")
        keys = ("loss_pct", "max_gap_ms", "jitter_ms", "latency_ms", "mos")
        if "record" in a:
            ctx.records[a["record"]] = {k: st[k] for k in keys}
        bad = [
            f"{name} {st[key]} {'<' if low else '>'} {a[arg]}"
            for arg, key, name, low in (
                ("max_loss_pct", "loss_pct", "loss %", False),
                ("max_gap_ms", "max_gap_ms", "gap ms", False),
                ("max_jitter_ms", "jitter_ms", "jitter ms", False),
                ("min_mos", "mos", "MOS", True),
            )
            if arg in a and (st[key] < a[arg] if low else st[key] > a[arg])
        ]
        if bad:
            raise StepFailed("; ".join(bad))

    def _route_get(self, a, ctx):
        iif, src = lan_probe(self.lab, a["node"])  # as forwarded LAN traffic, see phase 7
        out = self.lab.exec(a["node"], f"ip route get {a['dst']} from {src} iif {iif} mark {a['mark']}")[1]
        if route_dev(out) != a["expect_dev"]:
            raise StepFailed(f"dev {route_dev(out)}, want {a['expect_dev']}")

    def _state(self, a, ctx):
        st = self.lab.state(a["site"])
        bad = [
            f"{c} on {_class(st, a['site'], a['peer'], c).get('path')}, want {t}"
            for c, t in a["expect"].items()
            if _class(st, a["site"], a["peer"], c).get("path") != t
        ]
        if bad:
            raise StepFailed("; ".join(bad))

    def _wait_class(self, a, ctx):
        self._wait(a, ctx, self._class_probe(a))

    def _hold_class(self, a, ctx):
        probe = self._class_probe(a)
        t0 = self.clock()
        while True:
            ok, last = probe()
            if not ok:
                raise StepFailed(f"after {self.clock() - t0:.1f}s: {last}")
            if self.clock() - t0 >= a["seconds"]:
                return
            self.sleep(self.poll)

    def _impair(self, a, ctx):
        self.lab.impair(a["site"], a["transport"], a["profile"])
        ctx.marks["impair"] = self.clock()

    def _clear(self, a, ctx):
        self.lab.clear(a.get("site"), a.get("transport"))
        ctx.marks["clear"] = self.clock()

    def _flap(self, a, ctx):
        for _ in range(a["cycles"]):
            self.lab.impair(a["site"], a["transport"], a["profile"])
            self.sleep(a["on_s"])
            self.lab.impair(a["site"], a["transport"], "baseline")
            self.sleep(a["off_s"])

    def _chaos(self, a, ctx):
        rng = random.Random(a["seed"])
        end = self.clock() + a["seconds"]
        while (left := end - self.clock()) > 0:
            t, p = rng.choice(self.lab.intent.transports), rng.choice(a["profiles"])
            self.lab.impair(a["site"], t, p)
            self.sleep(min(a["hold"], left))
            self.lab.impair(a["site"], t, "baseline")
            rest = min(a["every"] - a["hold"], end - self.clock())
            if rest > 0:
                self.sleep(rest)

    def _switches(self, a) -> int:
        n = _class(self.lab.state(a["site"]), a["site"], a["peer"], a["class"]).get("switches")
        if not isinstance(n, int):
            raise StepFailed(f"/state has no switches counter for {a['class']}")
        return n

    def _switches_mark(self, a, ctx):
        ctx.switches[a["site"], a["peer"], a["class"]] = self._switches(a)

    def _switches_check(self, a, ctx):
        key = (a["site"], a["peer"], a["class"])
        if key not in ctx.switches:
            raise StepFailed("no switches_mark for this class earlier in the scenario")
        grew = self._switches(a) - ctx.switches[key]
        ctx.records[f"switches_{a['class']}"] = grew
        if grew > a["max"]:
            raise StepFailed(f"{grew} switches, at most {a['max']}")

    def _qos(self, a, ctx):
        self.lab.qos(a["mode"], a["sites"])

    def _iperf(self, a, ctx):
        it = self.lab.intent
        node, server = self.lab.host_of(a["from"]), it.host(it.hub, SERVER_ZONE)
        cmd = f"iperf3 -c {server} -p {IPERF_PORT} -t {a['seconds']} -B {it.host(a['from'], DATA_ZONE)}"
        self.lab.exec_bg(node, cmd)

        # The server runs one test at a time and sends a second client away, so a load that
        # never started would go unnoticed. Wait for the control and the data connection.
        def probe():
            out = self.lab.exec(node, f"ss -Htn state established '( dport = :{IPERF_PORT} )'")[1]
            n = len(out.splitlines())
            return n >= 2, f"iperf3 to {server} isn't running ({n} connections); is the server busy?"

        self._wait({"timeout": IPERF_START_S}, ctx, probe)

    def _counter(self, a, ctx):
        rc, out, err = self.lab.exec(a["node"], counter_cmd(a["name"]))
        n = nft_counter_packets(out) if rc == 0 else None
        if n is None:
            raise StepFailed(f"no counter {a['name']}: {_tail(err or out)}")
        if n > a["max"]:
            raise StepFailed(f"{n} packets, at most {a['max']}")

    def _wait_log(self, a, ctx):
        offset = ctx.log_offsets.get((a["node"], a["file"]), 0)

        def probe():
            text = self.lab.log_since(a["node"], a["file"], offset)
            return re.search(a["regex"], text, re.MULTILINE) is not None, f"no {a['regex']!r} in {a['file']}"

        self._wait(a, ctx, probe)

    def _wait_policy(self, a, ctx):
        def probe():
            p = self.lab.state(a["site"]).get("policy") or {}
            ok = all(p.get(k) == a[k] for k in ("version", "controller_ok") if k in a)
            return ok, f"policy {p.get('version')}, controller_ok {p.get('controller_ok')}"

        self._wait(a, ctx, probe)

    def _push_intent(self, path, ctx):
        self.lab.push_intent(path, lint=False)  # the controller lints; B03 pushes a broken file on purpose
        self.pushed_other = Path(path).resolve() != self.intent_path.resolve()
        ctx.marks["push_intent"] = self.clock()

    def _docker(self, a, ctx):
        self.lab.docker(a["cmd"], a["node"])

    def _host(self, cmd, ctx):
        rc = self.host(cmd)
        if rc != 0:
            raise StepFailed(f"`{cmd}` exited {rc}")

    def _sleep(self, seconds, ctx):
        self.sleep(seconds)


def _class(st: dict, site: str, peer: str, cls: str) -> dict:
    """/state classes.<peer>.<class>, or StepFailed if the agent doesn't report it."""
    try:
        info = st["classes"][peer][cls]
    except (KeyError, TypeError) as exc:
        raise StepFailed(f"{site} /state has no class {cls} toward {peer}") from exc
    if not isinstance(info, dict):
        raise StepFailed(f"{site} /state class {cls} toward {peer} is not an object")
    return info


def _tail(text: str, n: int = 200) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else "..." + text[-n:]
