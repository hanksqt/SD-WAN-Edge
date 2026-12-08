"""The `sdwan` command line (PROJECT_SPEC.md section 3.3).

Exit codes everywhere: 0 success, 1 checks failed, 2 runtime error, 3 bad input file.
"""

from __future__ import annotations

import argparse
import json
import sys

from .intent import VOIP_METRICS_PORT, VOIP_PORT, Intent, IntentError, load

DEFAULT_INTENT = "intents/intent.yaml"
CHECKS = ["underlay", "ike", "overlay", "classes"]
PROFILES = ["baseline", "blackout", "brownout", "lossy", "slow"]
QOS_MODES = ["on", "fifo", "off"]
GROUPS = ["core", "break", "slow", "all"]


def _load(path: str) -> Intent | None:
    """The linted intent, or None after printing every problem to stderr."""
    try:
        return load(path)
    except IntentError as exc:
        for p in exc.problems:
            print(f"{path}: {p}", file=sys.stderr)
        return None


def cmd_lint(args: argparse.Namespace) -> int:
    it = _load(args.intent)
    if it is None:
        return 3
    tunnels = sum(len(it.tunnels(b)) for b in it.branches)
    print(f"{args.intent}: ok, {len(it.sites)} sites, {tunnels} tunnels, policy {it.policy()['version']}")
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    from .render import render_all  # Jinja2 is only needed here, not on the edges

    it = _load(args.intent)
    if it is None:
        return 3
    try:
        written = render_all(it, args.output)
    except OSError as exc:
        print(f"sdwan render: {exc}", file=sys.stderr)
        return 2
    print(f"rendered {len(written)} files for {', '.join(it.sites)} into {args.output}/")
    return 0


def cmd_policy(args: argparse.Namespace) -> int:
    it = _load(args.intent)
    if it is None:
        return 3
    if args.site is not None and args.site not in it.sites:
        print(f"sdwan policy: unknown site {args.site}", file=sys.stderr)
        return 3
    policy = it.policy() if args.site is None else it.policy_for(args.site)
    print(json.dumps(policy, indent=2, sort_keys=True))
    return 0


def cmd_voip_send(args: argparse.Namespace) -> int:
    from . import voip

    try:
        sent = voip.send(args.dst, args.port, args.src, args.stream, args.pps, args.size, args.duration)
    except (ValueError, OSError) as exc:
        print(f"sdwan voip send: {exc}", file=sys.stderr)
        return 2
    print(
        f"stream {args.stream}: sent {sent} of {round(args.duration * args.pps)} packets to {args.dst}:{args.port}"
    )
    return 0


def cmd_voip_recv(args: argparse.Namespace) -> int:
    from . import voip

    try:
        voip.recv(args.port, args.metrics_port)
    except OSError as exc:
        print(f"sdwan voip recv: {exc}", file=sys.stderr)
        return 2
    return 0


def cmd_controller(args: argparse.Namespace) -> int:
    """Serve until killed. 2 if the certificates or the port can't be loaded, 3 for a bad --listen."""
    from . import controller

    host, _, port = args.listen.rpartition(":")
    if not host or not port.isdigit() or not 0 < int(port) < 65536:
        print(f"sdwan controller: --listen must be HOST:PORT, not {args.listen}", file=sys.stderr)
        return 3
    try:
        return controller.main(args.intent, args.ca, args.cert, args.key, args.crl, host, int(port))
    except OSError as exc:  # ssl.SSLError is an OSError: a bad cert or key, or the port is taken
        print(f"sdwan controller: {exc}", file=sys.stderr)
        return 2


def cmd_agent(args: argparse.Namespace) -> int:
    from .agent.main import run_agent

    return run_agent(args.config)


def cmd_probe_once(args: argparse.Namespace) -> int:
    """Probe a peer's responder a few times. 0 if any probe was answered, 1 if none, 2 on errors."""
    import socket

    from .agent.probe import TOS_CS6, send_probe

    if not 0 <= args.tunnel <= 0xFFFF or args.count < 1:
        print("sdwan probe once: --tunnel must be 0 to 65535 and --count at least 1", file=sys.stderr)
        return 2
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    except OSError as exc:
        print(f"sdwan probe once: {exc}", file=sys.stderr)
        return 2
    answered = 0
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, TOS_CS6)
        sock.bind((args.src, 0))
        for seq in range(1, args.count + 1):
            rtt = send_probe(sock, (args.dst, args.port), args.tunnel, seq)
            answered += rtt is not None
            print(f"seq {seq}: " + (f"{rtt:.2f} ms" if rtt is not None else "timeout"))
    except OSError as exc:
        print(f"sdwan probe once: {exc}", file=sys.stderr)
        return 2
    finally:
        sock.close()
    print(f"{answered} of {args.count} answered")
    return 0 if answered else 1


def _labctl(name: str):
    """A handler from sdwan.labctl.cli, imported only when a lab command runs."""

    def run(args: argparse.Namespace) -> int:
        from .labctl import cli as labcli

        return getattr(labcli, name)(args)

    return run


def _leaf(sub, name: str, help_: str, path: str, parents=(), *, func) -> argparse.ArgumentParser:
    p = sub.add_parser(name, help=help_, description=help_, parents=list(parents))
    p.set_defaults(func=func, cmd_path=path)
    return p


def _intent_arg(p: argparse.ArgumentParser, required: bool = False) -> None:
    if required:
        p.add_argument("--intent", required=True, metavar="F", help="intent file")
    else:
        p.add_argument("--intent", default=DEFAULT_INTENT, metavar="F", help="intent file")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sdwan", description="SD-WAN edge lab tooling.")
    sub = parser.add_subparsers(dest="cmd", metavar="COMMAND", required=True)

    p = _leaf(sub, "lint", "lint an intent file", "lint", func=cmd_lint)
    _intent_arg(p)

    p = _leaf(sub, "render", "render every edge's bootstrap files", "render", func=cmd_render)
    _intent_arg(p)
    p.add_argument("-o", "--output", default="build", metavar="DIR", help="output directory")

    p = _leaf(sub, "policy", "print the policy the controller serves", "policy", func=cmd_policy)
    _intent_arg(p)
    p.add_argument("--site", help="one site (default: every site)")

    p = _leaf(sub, "agent", "run the edge agent", "agent", func=cmd_agent)
    p.add_argument("--config", required=True, metavar="F", help="agent.json")

    p = _leaf(sub, "controller", "serve per-site policy over mutual TLS", "controller", func=cmd_controller)
    _intent_arg(p, required=True)
    p.add_argument("--ca", required=True, metavar="F", help="CA certificate")
    p.add_argument("--cert", required=True, metavar="F", help="server certificate")
    p.add_argument("--key", required=True, metavar="F", help="server private key")
    p.add_argument("--crl", metavar="F", help="CRL (PEM), re-read when it changes")
    p.add_argument("--listen", default="0.0.0.0:8443", metavar="HOST:PORT")

    voip = sub.add_parser("voip", help="VoIP-like stream sender and receiver")
    vsub = voip.add_subparsers(dest="voip_cmd", metavar="COMMAND", required=True)
    p = _leaf(vsub, "send", "send a VoIP-like stream", "voip send", func=cmd_voip_send)
    p.add_argument("--dst", required=True, metavar="IP")
    p.add_argument("--stream", required=True, type=int, metavar="N")
    p.add_argument("--port", type=int, default=VOIP_PORT)
    p.add_argument("--src", metavar="IP")
    p.add_argument("--pps", type=int, default=50)
    p.add_argument("--size", type=int, default=172)
    p.add_argument("--duration", type=int, default=30, metavar="SECONDS")
    p = _leaf(vsub, "recv", "receive streams, serve results over HTTP", "voip recv", func=cmd_voip_recv)
    p.add_argument("--port", type=int, default=VOIP_PORT)
    p.add_argument("--metrics-port", type=int, default=VOIP_METRICS_PORT)

    probe = sub.add_parser("probe", help="SLA probes")
    psub = probe.add_subparsers(dest="probe_cmd", metavar="COMMAND", required=True)
    p = _leaf(psub, "once", "send a few probes and print the RTTs", "probe once", func=cmd_probe_once)
    p.add_argument("--src", required=True, metavar="IP")
    p.add_argument("--dst", required=True, metavar="IP")
    p.add_argument("--port", type=int, default=4790)
    p.add_argument("--tunnel", type=int, default=0)
    p.add_argument("--count", type=int, default=5)

    # Every lab subcommand takes --intent: labctl reads it for ports and baselines.
    common = argparse.ArgumentParser(add_help=False)
    _intent_arg(common)
    lab = sub.add_parser("lab", help="drive the running lab")
    lsub = lab.add_subparsers(dest="lab_cmd", metavar="COMMAND", required=True)
    p = _leaf(lsub, "wait", "wait until every node is ready", "lab wait", [common], func=_labctl("cmd_wait"))
    p.add_argument("--timeout", type=int, default=300, metavar="SECONDS")
    p = _leaf(lsub, "check", "run one group of base checks", "lab check", [common], func=_labctl("cmd_check"))
    p.add_argument("check", choices=CHECKS)
    p = _leaf(lsub, "state", "print an edge agent's /state", "lab state", [common], func=_labctl("cmd_state"))
    p.add_argument("site")
    p = _leaf(
        lsub, "impair", "apply an impairment profile", "lab impair", [common], func=_labctl("cmd_impair")
    )
    p.add_argument("site")
    p.add_argument("transport")
    p.add_argument("profile", choices=PROFILES)
    p = _leaf(lsub, "qos", "switch WAN QoS on the edges", "lab qos", [common], func=_labctl("cmd_qos"))
    p.add_argument("mode", choices=QOS_MODES)
    p.add_argument("--sites", default="hub,br1,br2", help="comma separated")
    p = _leaf(
        lsub,
        "push-intent",
        "publish an intent to the controller",
        "lab push-intent",
        [common],
        func=_labctl("cmd_push_intent"),
    )
    p.add_argument("file", metavar="FILE")
    p = _leaf(
        lsub,
        "scenarios",
        "run scenarios and write a report",
        "lab scenarios",
        [common],
        func=_labctl("cmd_scenarios"),
    )
    p.add_argument("--group", choices=GROUPS, default="core")
    p.add_argument("--only", metavar="IDS", help="comma separated, e.g. S01,S07 (any group, file order)")
    p.add_argument("--report", default="reports/scenarios.md", metavar="F")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
