"""Render every edge's bootstrap files from the intent (PROJECT_SPEC.md phase 4).

`render_site` is pure: intent in, {file name: text} out, golden tested.
`render_all` is the only part that writes to disk.
"""

from __future__ import annotations

import json
from pathlib import Path

import jinja2

from . import intent as I

TEMPLATES = ("swanctl.conf", "network.sh", "nftables.nft", "qos.sh")
FILES = (*TEMPLATES, "agent.json")
EXECUTABLE = frozenset({"network.sh", "qos.sh"})

_env = jinja2.Environment(
    loader=jinja2.FileSystemLoader(Path(__file__).parent / "templates"),
    undefined=jinja2.StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
    keep_trailing_newline=True,
    autoescape=False,  # shell, nft and swanctl text, not HTML
)


def nft_set(items) -> str:
    """An nftables anonymous set: names quoted, numbers bare. Always braced."""
    return "{ " + ", ".join(f'"{x}"' if isinstance(x, str) else str(x) for x in items) + " }"


def classify_rules(it: I.Intent, site: str) -> list[str]:
    """The classify chain, first match wins (W33). Branches hold the clients and match
    destination ports; the hub holds the servers, so it matches source ports on its
    LANs and trusts the DSCP a branch already set on tunnel traffic (render rule 2)."""
    s = it.site(site)
    lans = [lan["name"] for lan in s["lans"]]
    hub = it.is_hub(site)
    port_dir = "sport" if hub else "dport"
    rules = []
    for c in it.classes:
        m = it.data["app_classes"][c]["match"]
        in_zone = [lan["name"] for lan in s["lans"] if lan["zone"] in m.get("zones", [])]
        if in_zone:  # render rule 3: only where the site has that zone
            rules.append(f"iifname {nft_set(in_zone)} jump c_{c}")
        for proto in ("udp", "tcp"):
            ports = m.get(f"{proto}_ports")
            if ports:
                rules.append(f"iifname {nft_set(lans)} {proto} {port_dir} {nft_set(ports)} jump c_{c}")
        if not m:
            rules.append(f"iifname {nft_set(lans)} jump c_{c}")
    if hub:
        vti = f'"{I.VTI_PREFIX}*"'
        for c in it.classes:
            v = it.data["app_classes"][c]
            dscp = f" ip dscp {v['dscp']}" if v["match"] else ""
            rules.append(f"iifname {vti}{dscp} jump c_{c}")
    return rules


def site_context(it: I.Intent, site: str) -> dict:
    s, d = it.site(site), it.data
    A, Q = d["app_classes"], d["qos"]
    tunnels = it.tunnels(site)
    first_dev = {(t.peer, t.transport): t.dev for t in tunnels}
    classes = [
        {
            "name": c,
            "mark_hex": f"{A[c]['mark']:#x}",
            "table": A[c]["table"],
            "dscp": A[c]["dscp"],
            "pref": I.RULE_PREF_CLASS + i,
        }
        for i, c in enumerate(it.classes)
    ]
    wans = [
        {
            "transport": t,
            "underlay": d["transports"][t]["underlay"],
            "kbit": s["wan"][t]["shape_mbps"] * 1000,
            "mbps": s["wan"][t]["shape_mbps"],
            **s["wan"][t],
        }
        for t in it.transports
    ]
    return {
        "source": it.source,
        "site": site,
        "is_hub": it.is_hub(site),
        "identity": s["identity"],
        "summary": s["summary"],
        "trunk": s.get("trunk"),
        "lans": [{"vlan": None, **lan} for lan in s["lans"]],
        "lan_set": nft_set([lan["name"] for lan in s["lans"]]),
        "wans": wans,
        "wan_set": nft_set([w["interface"] for w in wans]),
        "tunnels": tunnels,
        "mtu": d["overlay"]["mtu"],
        "fail_closed": d["overlay"]["fail_closed"],
        "controller": d["controller"],
        "ike": d["ike"],
        "classes": classes,
        "classify": classify_rules(it, site),
        "default_table": A[it.classes[-1]]["table"],
        "mark_mask": f"{I.MARK_MASK:#x}",
        "pref": {"local": I.RULE_PREF_LOCAL, "lo": I.RULE_PREF_LO, "cls": I.RULE_PREF_CLASS},
        # render rule 4: every class starts on the first transport it prefers
        "bootstrap": [
            {"prefix": prefix, "dev": first_dev[(peer, A[c]["prefer"][0])], "table": A[c]["table"]}
            for c in it.classes
            for peer in it.peers_of(site)
            for prefix in it.prefixes(site, peer)
        ],
        "vti_glob": f'"{I.VTI_PREFIX}*"',
        "mgmt_if": I.MGMT_IF,
        "metrics_port": I.METRICS_PORT,
        "probe_port": d["overlay"]["probe"]["port"],
        "ike_ports": nft_set(I.IKE_PORTS),
        "queues": [
            {"name": q, **Q[q], "tos": [f"{I.tos(x):#04x}" for x in Q[q]["dscp"]]} for q in it.classes
        ],
        "default_classid": Q[it.classes[-1]]["classid"],
        "pfifo_limit": I.QOS_PFIFO_LIMIT,
        "fifo_limit": I.QOS_FIFO_LIMIT,
    }


def agent_config(it: I.Intent, site: str) -> dict:
    """agent.json: everything the edge agent needs, so it never reads the intent."""
    d, sw = it.data, I.SWANCTL_DIR
    A = d["app_classes"]
    return {
        "classes": {c: {"mark": A[c]["mark"], "table": A[c]["table"]} for c in it.classes},
        "controller": {
            "ca": f"{sw}/x509ca/{I.CA_FILE}",
            "cache": I.POLICY_CACHE,
            "cert": f"{sw}/x509/{site}.crt",
            "key": f"{sw}/private/{site}.key",
            "poll_s": d["controller"]["poll_s"],
            "url": it.controller_url(site),
        },
        "decision": dict(d["overlay"]["decision"]),
        "decision_log": I.DECISION_LOG,
        "metrics": {"host": I.METRICS_HOST, "port": I.METRICS_PORT},
        "peers": {
            peer: {
                "prefixes": it.prefixes(site, peer),
                "tunnels": {
                    t.transport: {
                        "dev": t.dev,
                        "ike": t.ike,
                        "key": t.key,
                        "local": t.local,
                        "remote": t.remote,
                    }
                    for t in it.tunnels(site)
                    if t.peer == peer
                },
            }
            for peer in it.peers_of(site)
        },
        "policy": it.policy_for(site),
        "probe": {**d["overlay"]["probe"], "tos": I.tos(I.PROBE_DSCP)},
        "role": it.site(site)["role"],
        "site": site,
    }


def render_site(it: I.Intent, site: str) -> dict[str, str]:
    ctx = site_context(it, site)
    out = {name: _env.get_template(f"{name}.j2").render(ctx) for name in TEMPLATES}
    out["agent.json"] = json.dumps(agent_config(it, site), indent=2, sort_keys=True) + "\n"
    return out


def render_all(it: I.Intent, outdir: str | Path) -> list[Path]:
    written = []
    for site in it.sites:
        d = Path(outdir) / site
        d.mkdir(parents=True, exist_ok=True)
        for name, text in render_site(it, site).items():
            p = d / name
            p.write_text(text)
            p.chmod(0o755 if name in EXECUTABLE else 0o644)
            written.append(p)
    return written
