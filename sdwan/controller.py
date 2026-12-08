"""The SD-WAN controller: serves each site its app-route policy over mutual TLS.

GET /v1/policy/<site>
  200  policy JSON, ETag = policy version
  304  If-None-Match matched (nothing changed)
  403  client certificate SAN is not <site>.sdwan.test
  404  unknown site
The client must present a device certificate from the SD-WAN CA that the CRL
doesn't list. The intent file and the CRL are re-read when they change on disk,
so a policy push or a revocation needs no restart.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .intent import IntentError, load

log = logging.getLogger("sdwan.controller")


def server_context(ca: str, cert: str, key: str, crl: str | None) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    ctx.load_verify_locations(cafile=ca)
    ctx.verify_mode = ssl.CERT_REQUIRED
    if crl:
        ctx.load_verify_locations(cafile=crl)  # PEM CRL goes in the same store
        ctx.verify_flags |= ssl.VERIFY_CRL_CHECK_LEAF
    return ctx


def _mtime(path: str | None) -> float | None:
    try:
        return os.stat(path).st_mtime_ns if path else None
    except OSError:
        return None


class Reloading:
    """Holds the TLS context and the policies, rebuilding them when files change."""

    def __init__(self, intent_path: str, ca: str, cert: str, key: str, crl: str | None):
        self.intent_path, self.ca, self.cert, self.key, self.crl = intent_path, ca, cert, key, crl
        self._lock = threading.Lock()
        self._crl_mtime = self._intent_mtime = None
        self._ctx: ssl.SSLContext | None = None
        self._policies: dict[str, dict] = {}

    def context(self) -> ssl.SSLContext:
        with self._lock:
            m = _mtime(self.crl)
            if self._ctx is None or m != self._crl_mtime:
                self._ctx = server_context(self.ca, self.cert, self.key, self.crl)
                self._crl_mtime = m
                log.info("TLS context loaded (CRL mtime %s)", m)
            return self._ctx

    def policies(self) -> dict[str, dict]:
        with self._lock:
            m = _mtime(self.intent_path)
            if m != self._intent_mtime:
                try:
                    it = load(self.intent_path)
                    self._policies = {s: it.policy_for(s) for s in it.sites}
                    log.info("intent loaded, policy %s", it.policy()["version"])
                except (OSError, IntentError, ValueError) as exc:
                    # Keep serving the last good policy. A typo must not reach the edges.
                    log.error("intent rejected, keeping the previous policy: %s", exc)
                self._intent_mtime = m
            return self._policies


def peer_dns_names(sock: ssl.SSLSocket) -> set[str]:
    cert = sock.getpeercert() or {}
    return {v for k, v in cert.get("subjectAltName", ()) if k == "DNS"}


class Handler(BaseHTTPRequestHandler):
    server: ControllerServer

    def setup(self) -> None:
        self.request.do_handshake()  # TLS happens here, in the worker thread
        super().setup()

    def do_GET(self):
        parts = self.path.strip("/").split("/")  # v1/policy/<site>
        if len(parts) != 3 or parts[:2] != ["v1", "policy"]:
            return self._send(404, {"error": "not found"})
        site = parts[2]
        if f"{site}.sdwan.test" not in peer_dns_names(self.connection):
            return self._send(403, {"error": "certificate does not match site"})
        policy = self.server.state.policies().get(site)
        if policy is None:
            return self._send(404, {"error": "unknown site"})
        etag = f'"{policy["version"]}"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.end_headers()
            return None
        return self._send(200, policy, etag)

    def _send(self, code: int, body: dict, etag: str | None = None) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if etag:
            self.send_header("ETag", etag)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        log.info("%s %s", self.client_address[0], fmt % args)


class ControllerServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, state: Reloading):
        self.state = state
        super().__init__(addr, Handler)

    def get_request(self) -> tuple[socket.socket, tuple]:
        sock, addr = self.socket.accept()
        # Wrap each connection with the current context, so a new CRL applies
        # to the next handshake. The handshake itself runs in Handler.setup().
        tls = self.state.context().wrap_socket(sock, server_side=True, do_handshake_on_connect=False)
        return tls, addr

    def handle_error(self, request, client_address) -> None:
        log.warning("TLS or request error from %s", client_address[0])


def serve(addr: tuple[str, int], state: Reloading) -> ControllerServer:
    return ControllerServer(addr, state)


def main(intent: str, ca: str, cert: str, key: str, crl: str | None, host: str, port: int) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    state = Reloading(intent, ca, cert, key, crl)
    state.context()
    state.policies()
    httpd = serve((host, port), state)
    log.info("controller listening on %s:%d", host, port)
    httpd.serve_forever()
    return 0
