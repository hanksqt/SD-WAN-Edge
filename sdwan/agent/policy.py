"""The policy an edge steers by: validated, cached on disk, fetched over mutual TLS.

Sources, in the order an edge trusts them at start: the bootstrap policy rendered into
agent.json, then a valid cache from an earlier run, then whatever the controller serves
(W44: the controller isn't in the forwarding path, the edge keeps its last good policy).
"""

from __future__ import annotations

import copy
import json
import math
import os
import ssl
import threading
import urllib.error
import urllib.request
from pathlib import Path

SLA_KEYS = ("max_rtt_ms", "max_jitter_ms", "max_loss_pct")
FETCH_TIMEOUT = 3.0


def validate_policy(p, classes: list[str], transports: list[str], site: str | None = None) -> list[str]:
    """Problems with a policy body ([] if it's usable)."""
    if not isinstance(p, dict):
        return ["policy must be a JSON object"]
    problems = []
    if not isinstance(p.get("version"), str) or not p["version"]:
        problems.append("version must be a non-empty string")
    if site is not None and p.get("site", site) != site:
        problems.append(f"policy is for site {p.get('site')}, not {site}")
    cl = p.get("classes")
    if not isinstance(cl, dict):
        return [*problems, "classes must be an object"]
    if sorted(cl) != sorted(classes):
        problems.append(
            f"classes must be exactly {', '.join(sorted(classes))}, not {', '.join(sorted(map(str, cl)))}"
        )
    for name, c in cl.items():
        if not isinstance(c, dict):
            problems.append(f"{name}: must be an object")
            continue
        prefer = c.get("prefer")
        if (
            not isinstance(prefer, list)
            or sorted(map(str, prefer)) != sorted(transports)
            or len(set(prefer)) != len(prefer)
        ):
            problems.append(
                f"{name}: prefer must list every transport ({', '.join(sorted(transports))}) once"
            )
        sla = c.get("sla")
        if not isinstance(sla, dict):
            problems.append(f"{name}: sla must be an object")
            continue
        for k, v in sla.items():
            if k not in SLA_KEYS:
                problems.append(f"{name}: unknown SLA key {k}")
            elif isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v) or v < 0:
                problems.append(f"{name}: {k} must be a number at or above 0")
    return problems


class PolicyStore:
    """The current policy and where it came from: bootstrap, cache or controller. Thread safe."""

    def __init__(
        self,
        bootstrap: dict,
        classes: list[str],
        transports: list[str],
        cache_path: str | Path,
        site: str | None = None,
    ):
        self.classes, self.transports, self.site = list(classes), list(transports), site
        self.cache_path = Path(cache_path)
        problems = validate_policy(bootstrap, classes, transports, site)
        if problems:
            raise ValueError("bootstrap policy: " + "; ".join(problems))
        self._lock = threading.Lock()
        self._policy, self.source = copy.deepcopy(bootstrap), "bootstrap"
        self.rejected = 0
        self.last_error = ""
        cached = self._read_cache()
        if cached is not None:
            self._policy, self.source = cached, "cache"

    def _read_cache(self) -> dict | None:
        try:
            p = json.loads(self.cache_path.read_text())
        except (OSError, ValueError):
            return None  # no cache yet, or a corrupt one: ignore it
        return p if not validate_policy(p, self.classes, self.transports, self.site) else None

    def current(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._policy)

    @property
    def version(self) -> str:
        with self._lock:
            return self._policy["version"]

    def offer(self, p) -> bool:
        """Install `p` if it's valid and cache it. Returns False (and counts it) if it isn't.
        A cache write failure doesn't undo the install: it's kept in last_error."""
        problems = validate_policy(p, self.classes, self.transports, self.site)
        with self._lock:
            if problems:
                self.rejected += 1
                self.last_error = "; ".join(problems)
                return False
            self._policy, self.source = copy.deepcopy(p), "controller"
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_name(self.cache_path.name + ".tmp")
            tmp.write_text(json.dumps(p, sort_keys=True))
            os.replace(tmp, self.cache_path)
        except OSError as exc:
            self.last_error = f"cache write failed: {exc}"
        return True


def client_context(ca: str, cert: str, key: str) -> ssl.SSLContext:
    """Mutual TLS toward the controller: TLS 1.2 at least, the server cert must chain to
    the lab CA and match the URL's host name."""
    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=ca)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_cert_chain(cert, key)
    return ctx


def fetch(
    url: str, ctx: ssl.SSLContext, etag: str | None = None, timeout: float = FETCH_TIMEOUT
) -> tuple[int, bytes, str | None]:
    """GET with If-None-Match. Returns (status, body, etag): 304 keeps the old etag.
    Raises OSError (URLError, TLS errors, timeouts) when the controller can't be reached."""
    req = urllib.request.Request(url, headers={"If-None-Match": etag} if etag else {})
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx)
    )
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, r.read(), r.headers.get("ETag", etag)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), etag
