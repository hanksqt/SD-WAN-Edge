"""Prometheus text from an agent snapshot, and the agent's HTTP endpoints:
/metrics, /state and /healthz (nftables only lets eth0 reach them)."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .ike import tunnel_up

log = logging.getLogger("sdwan.agent")


def _labels(**kw) -> str:
    esc = {ord("\\"): "\\\\", ord('"'): '\\"', ord("\n"): "\\n"}
    return "{" + ",".join(f'{k}="{str(v).translate(esc)}"' for k, v in kw.items()) + "}"


def _num(v) -> str:
    return "NaN" if v is None else f"{v:.3f}"


def render_metrics(snap: dict) -> str:
    site = snap["site"]
    out: list[str] = []

    def family(name: str, kind: str, help_: str, samples) -> None:
        out.append(f"# HELP {name} {help_}")
        out.append(f"# TYPE {name} {kind}")
        out.extend(f"{name}{_labels(**labels)} {value}" for labels, value in samples)

    paths = [(peer, t, s) for peer, ts in snap["paths"].items() for t, s in ts.items()]
    family(
        "sdwan_path_up",
        "gauge",
        "1 if the tunnel answers probes",
        [({"site": site, "peer": p, "transport": t}, int(s["up"])) for p, t, s in paths],
    )
    for key, help_ in (
        ("rtt_ms", "mean probe RTT over the window"),
        ("jitter_ms", "mean RTT change between answered probes"),
        ("loss_pct", "unanswered probes over the window, percent"),
    ):
        family(
            f"sdwan_path_{key}",
            "gauge",
            help_,
            [({"site": site, "peer": p, "transport": t}, _num(s[key])) for p, t, s in paths],
        )
    classes = [(peer, c, info) for peer, cs in snap["classes"].items() for c, info in cs.items()]
    family(
        "sdwan_class_path",
        "gauge",
        "1 for the transport each class uses toward each peer",
        [
            ({"site": site, "peer": p, "class": c, "transport": t}, int(info["path"] == t))
            for p, c, info in classes
            for t in snap["transports"]
        ],
    )
    family(
        "sdwan_path_switches_total",
        "counter",
        "path changes per class, not counting the first decision",
        [({"site": site, "peer": p, "class": c}, info["switches"]) for p, c, info in classes],
    )
    family(
        "sdwan_ike_sa_up",
        "gauge",
        "1 if the IKE_SA is ESTABLISHED and its CHILD_SA INSTALLED",
        [({"site": site, "conn": conn}, int(tunnel_up(snap["ike"], conn))) for conn in snap["ike"]],
    )
    pol = snap["policy"]
    family(
        "sdwan_policy_info",
        "gauge",
        "the policy in use and where it came from",
        [({"site": site, "version": pol["version"], "source": pol["source"]}, 1)],
    )
    family(
        "sdwan_controller_reachable",
        "gauge",
        "1 if the last policy poll reached the controller",
        [({"site": site}, int(bool(pol["controller_ok"])))],
    )
    return "\n".join(out) + "\n"  # fmt: skip


def make_handler(snapshot: Callable[[], dict]) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            try:
                if self.path == "/metrics":
                    body, ctype = (
                        render_metrics(snapshot()).encode(),
                        "text/plain; version=0.0.4; charset=utf-8",
                    )
                elif self.path == "/state":
                    body, ctype = (json.dumps(snapshot(), indent=2) + "\n").encode(), "application/json"
                elif self.path == "/healthz":
                    body, ctype = b"ok\n", "text/plain"
                else:
                    self.send_error(404)
                    return
            except Exception:
                log.exception("serving %s failed", self.path)
                self.send_error(500)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # Prometheus scrapes every few seconds: keep docker logs readable
            pass

    return Handler


def serve(host: str, port: int, snapshot: Callable[[], dict]) -> ThreadingHTTPServer:
    """Start the server on a daemon thread. Raises OSError if the port can't be bound."""
    server = ThreadingHTTPServer((host, port), make_handler(snapshot))
    threading.Thread(target=server.serve_forever, daemon=True, name="metrics").start()
    return server
