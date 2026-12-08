"""A VoIP-like stream: sender, receiver and per-stream stats (PROJECT_SPEC.md phase 8).

Packet: magic b'VOIP' | stream u32 | seq u32 | t_send_ns u64 (network order), zero
padded to 172 bytes (G.711 with 20 ms frames: 160 bytes of audio plus a 12 byte RTP
header), 50 per second. One-way latency is only real because sender and receiver
share one kernel clock (W45).
"""

from __future__ import annotations

import json
import re
import socket
import struct
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .intent import METRICS_HOST, VOIP_METRICS_PORT, VOIP_PORT
from .mos import mos

MAGIC = b"VOIP"
HEADER = struct.Struct("!4sIIQ")  # 20 bytes
PPS = 50
SIZE = 172
MAX_SIZE = 65507  # the largest UDP payload over IPv4
U32 = 2**32
MAX_SPAN = PPS * 86400  # seqs tracked per stream (a day of voice): bounds the bitmap at 540 KB
MAX_STREAMS = 1024  # streams held at once: a stray sender can't grow the receiver forever


def pack(stream: int, seq: int, t_send_ns: int, size: int = SIZE) -> bytes:
    if not HEADER.size <= size <= MAX_SIZE:
        raise ValueError(f"size must be {HEADER.size} to {MAX_SIZE} bytes, not {size}")
    return HEADER.pack(MAGIC, stream, seq, t_send_ns).ljust(size, b"\0")


def unpack(data: bytes) -> tuple[int, int, int] | None:
    """(stream, seq, t_send_ns), or None for anything that isn't one of ours."""
    if len(data) < HEADER.size:
        return None
    magic, stream, seq, t_send_ns = HEADER.unpack_from(data)
    return (stream, seq, t_send_ns) if magic == MAGIC else None


class StreamStats:
    """Loss, duplicates, mean one-way latency, RFC 3550 jitter and the longest outage."""

    def __init__(self, stream: int, frame_ms: float = 1000 / PPS):
        self.stream = stream
        self.frame_ms = frame_ms
        self.first: int | None = None
        self.highest = -1
        self.bits = bytearray()  # bit i set: seq first + i arrived
        self.received = 0
        self.duplicates = 0
        self.ignored = 0
        self.latency_ns = 0
        self.jitter_ns = 0.0
        self.last_transit: int | None = None

    def add(self, seq: int, t_send_ns: int, t_recv_ns: int) -> None:
        if self.first is None:
            self.first = seq
        i = seq - self.first
        if not 0 <= i < MAX_SPAN:
            self.ignored += 1  # older than the first seen (from before a reset), or absurdly far ahead
            return
        byte, bit = divmod(i, 8)
        if byte >= len(self.bits):
            self.bits.extend(bytes(byte + 1 - len(self.bits)))
        if self.bits[byte] >> bit & 1:
            self.duplicates += 1
            return
        self.bits[byte] |= 1 << bit
        self.received += 1
        self.highest = max(self.highest, seq)
        transit = t_recv_ns - t_send_ns
        self.latency_ns += transit
        if self.last_transit is not None:  # J += (|D| - J) / 16, in arrival order
            self.jitter_ns += (abs(transit - self.last_transit) - self.jitter_ns) / 16
        self.last_transit = transit

    def longest_gap(self) -> int:
        """The longest run of missing seqs between the first and the highest seen."""
        if self.first is None:
            return 0
        run = best = 0
        for i in range(self.highest - self.first + 1):
            if self.bits[i >> 3] >> (i & 7) & 1:
                run = 0
            else:
                run += 1
                best = max(best, run)
        return best

    def snapshot(self) -> dict:
        expected = self.highest - self.first + 1 if self.received else 0
        lost = expected - self.received
        loss_pct = 100 * lost / expected if expected else 0.0
        latency_ms = self.latency_ns / self.received / 1e6 if self.received else 0.0
        jitter_ms = self.jitter_ns / 1e6
        return {
            "stream": self.stream,
            "first_seq": self.first,
            "highest_seq": self.highest if self.received else None,
            "expected": expected,
            "received": self.received,
            "lost": lost,
            "loss_pct": round(loss_pct, 2),
            "duplicates": self.duplicates,
            "ignored": self.ignored,
            "latency_ms": round(latency_ms, 2),
            "jitter_ms": round(jitter_ms, 2),
            "max_gap_ms": round(self.longest_gap() * self.frame_ms, 1),
            "mos": mos(latency_ms, jitter_ms, loss_pct) if self.received else 0.0,
        }


class Receiver:
    """Every stream's stats, shared by the UDP loop and the HTTP server."""

    def __init__(self, max_streams: int = MAX_STREAMS):
        self.max_streams = max_streams
        self._streams: dict[int, StreamStats] = {}
        self._lock = threading.Lock()

    def handle(self, data: bytes, t_recv_ns: int) -> bool:
        p = unpack(data)
        if p is None:
            return False
        stream, seq, t_send_ns = p
        with self._lock:
            s = self._streams.get(stream)
            if s is None:
                if len(self._streams) >= self.max_streams:
                    return False
                s = self._streams[stream] = StreamStats(stream)
            s.add(seq, t_send_ns, t_recv_ns)
        return True

    def snapshot(self, stream: int | None = None) -> dict | None:
        """One stream's stats (None if unknown), or {"streams": [...]} for all of them."""
        with self._lock:
            if stream is not None:
                s = self._streams.get(stream)
                return s.snapshot() if s else None
            return {"streams": [self._streams[k].snapshot() for k in sorted(self._streams)]}

    def reset(self, stream: int | None = None) -> int:
        """Forget one stream or all of them. Returns how many were dropped."""
        with self._lock:
            if stream is None:
                n = len(self._streams)
                self._streams.clear()
                return n
            return 1 if self._streams.pop(stream, None) else 0


STREAMS_PATH = re.compile(r"/streams(?:/(\d{1,10}))?/?")


def make_handler(rx: Receiver) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _route(self) -> tuple[bool, int | None]:
            m = STREAMS_PATH.fullmatch(self.path)
            if not m:
                return False, None
            sid = int(m.group(1)) if m.group(1) else None
            return (sid is None or sid < U32), sid

        def _reply(self, code: int, body: dict) -> None:
            data = json.dumps(body, sort_keys=True).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            ok, sid = self._route()
            body = rx.snapshot(sid) if ok else None
            if body is None:
                self._reply(404, {"error": "not found"})
            else:
                self._reply(200, body)

        def do_DELETE(self):
            ok, sid = self._route()
            n = rx.reset(sid) if ok else 0
            if ok and (sid is None or n):
                self._reply(200, {"deleted": n})
            else:
                self._reply(404, {"error": "not found"})

        def log_message(self, *args):  # quiet: dc-srv's start.sh doesn't redirect it
            pass

    return Handler


def serve_udp(sock: socket.socket, rx: Receiver, stop: threading.Event, now_ns=time.time_ns) -> None:
    """Feed every datagram to the receiver until `stop` is set. Stamps right after recvfrom."""
    sock.settimeout(0.5)
    while not stop.is_set():
        try:
            data, _ = sock.recvfrom(2048)
        except TimeoutError:
            continue
        rx.handle(data, now_ns())


def recv(port: int = VOIP_PORT, metrics_port: int = VOIP_METRICS_PORT, host: str = METRICS_HOST) -> None:
    """UDP `port` on every address, results over HTTP on `host:metrics_port`. Runs until killed.
    Raises OSError if either port can't be bound."""
    rx = Receiver()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", port))
    http = ThreadingHTTPServer((host, metrics_port), make_handler(rx))
    threading.Thread(target=http.serve_forever, daemon=True).start()
    try:
        serve_udp(sock, rx, threading.Event())
    finally:
        http.shutdown()
        sock.close()


def send(
    dst: str,
    port: int = VOIP_PORT,
    src: str | None = None,
    stream: int = 0,
    pps: int = PPS,
    size: int = SIZE,
    duration_s: float = 30,
    tos: int = 0,
    *,
    sock=None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    now_ns: Callable[[], int] = time.time_ns,
) -> int:
    """Send `duration_s * pps` packets paced against `clock`. Returns how many left the socket:
    a sendto error (a blackholed route) is ignored, the receiver counts it as lost.
    TOS stays 0 by default: the branch edge marks DSCP (the trust boundary)."""
    if pps <= 0 or duration_s <= 0:
        raise ValueError("pps and duration must be above 0")
    if not 0 <= stream < U32:
        raise ValueError(f"stream must be 0 to {U32 - 1}")
    n = round(duration_s * pps)
    if n > U32:
        raise ValueError("too many packets for a u32 seq")
    pack(stream, 0, 0, size)  # validates size before anything is opened
    own = sock is None
    if own:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        if own and tos:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, tos)
        if own and src:
            sock.bind((src, 0))
        start, sent = clock(), 0
        for seq in range(n):
            delay = start + seq / pps - clock()
            if delay > 0:
                sleep(delay)
            try:
                sock.sendto(pack(stream, seq, now_ns(), size), (dst, port))
                sent += 1
            except OSError:
                pass
        return sent
    finally:
        if own:
            sock.close()
