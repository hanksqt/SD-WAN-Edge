"""IKE state from `swanctl --list-sas --noblock` (W23: without --noblock a busy IKE_SA
can hang the caller). The parser is pure; `list_sas` runs swanctl through an
injected runner. Regexes written against tests/fixtures/list-sas-*.txt (phase 6).
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable

LIST_SAS = ["swanctl", "--list-sas", "--noblock"]

# br1-mpls: #2, ESTABLISHED, IKEv2, aa2c8cd75eb82201_i 5065ae894d12def3_r*
IKE_LINE = re.compile(r"^(?P<name>[^\s:]+): #\d+, (?P<state>[A-Z_]+), IKEv\d")
#   br1-inet: #4, reqid 4, INSTALLED, TUNNEL-in-UDP, ESP:AES_GCM_16-256
CHILD_LINE = re.compile(r"^\s+(?P<name>[^\s:]+): #\d+, reqid \d+, (?P<state>[A-Z_]+), (?P<mode>[A-Za-z-]+),")


def parse_list_sas(text: str) -> dict[str, dict]:
    """{conn: {"ike": state, "children": {child: state}}}.

    A connection can show two IKE_SAs during a reauth, and a child two CHILD_SAs
    during a rekey: ESTABLISHED and INSTALLED win, so a tunnel that is up counts as up.
    """
    out: dict[str, dict] = {}
    current = None
    for line in text.splitlines():
        if m := IKE_LINE.match(line):
            current = out.setdefault(m["name"], {"ike": m["state"], "children": {}})
            if m["state"] == "ESTABLISHED":
                current["ike"] = "ESTABLISHED"
        elif current is not None and (m := CHILD_LINE.match(line)):
            children = current["children"]
            if children.get(m["name"]) != "INSTALLED":
                children[m["name"]] = m["state"]
    return out


def tunnel_up(sas: dict[str, dict], conn: str) -> bool:
    """The IKE_SA is ESTABLISHED and its CHILD_SA of the same name is INSTALLED."""
    sa = sas.get(conn)
    return bool(sa) and sa["ike"] == "ESTABLISHED" and sa["children"].get(conn) == "INSTALLED"


def list_sas(
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run, timeout: float = 5
) -> dict[str, dict]:
    """Run swanctl and parse it. Raises OSError or subprocess.TimeoutExpired on failure."""
    r = run(LIST_SAS, capture_output=True, text=True, timeout=timeout, check=False)
    if r.returncode != 0:
        raise OSError(f"swanctl --list-sas failed: {r.stderr.strip()}")
    return parse_list_sas(r.stdout)
