"""SLA probes: wire format, per-tunnel bookkeeping, and the socket loops.

Packet (20 bytes, network order):  magic b'SDWP' | ver u8 | kind u8 (1=req, 2=resp)
                                   | tunnel u16 | seq u32 | t_send_ns u64
The responder echoes the packet back with kind=2. Probes and replies carry DSCP
CS6 (TOS 0xC0), so they ride the priority queue like BFD does on real SD-WAN.
RTT is measured against the sender's own send time, not the echoed timestamp.
"""

from __future__ import annotations

import select
import socket
import struct
import threading
import time
from collections.abc import Callable

from .stats import ProbeWindow

FMT = "!4sBBHIQ"
SIZE = struct.calcsize(FMT)
MAGIC = b"SDWP"
REQ, RESP = 1, 2
TOS_CS6 = 0xC0


def pack(kind: int, tunnel: int, seq: int, t_ns: int) -> bytes:
    return struct.pack(FMT, MAGIC, 1, kind, tunnel, seq, t_ns)


def unpack(data: bytes) -> tuple[int, int, int, int] | None:
    if len(data) != SIZE:
        return None
    magic, ver, kind, tunnel, seq, t_ns = struct.unpack(FMT, data)
    if magic != MAGIC or ver != 1 or kind not in (REQ, RESP):
        return None
    return kind, tunnel, seq, t_ns


def responder(sock: socket.socket, budget: int | None = None, stop: threading.Event | None = None) -> None:
    """Echo probe requests. budget=None runs until `stop` is set."""
    n = 0
    sock.settimeout(0.5)
    while budget is None or n < budget:
        if stop is not None and stop.is_set():
            return
        try:
            data, addr = sock.recvfrom(64)
        except TimeoutError:
            continue
        n += 1
        msg = unpack(data)
        if msg and msg[0] == REQ:
            sock.sendto(pack(RESP, msg[1], msg[2], msg[3]), addr)


def send_probe(
    sock: socket.socket, dst: tuple[str, int], tunnel: int, seq: int, timeout: float = 1.0
) -> float | None:
    """Blocking one-shot probe. Used by tests and `sdwan probe once`; the agent
    uses ProbeTracker and run_prober instead."""
    sock.settimeout(timeout)
    sock.sendto(pack(REQ, tunnel, seq, time.monotonic_ns()), dst)
    deadline = time.monotonic() + timeout
    while True:
        try:
            data, _ = sock.recvfrom(64)
        except TimeoutError:
            return None
        msg = unpack(data)
        if msg and msg[0] == RESP and msg[1] == tunnel and msg[2] == seq:
            return (time.monotonic_ns() - msg[3]) / 1e6
        if time.monotonic() > deadline:  # late or stray replies are ignored
            return None


class ProbeTracker:
    """Pure bookkeeping for one tunnel: which probes are in flight, which were
    answered and which timed out. Every resolved probe goes into the window."""

    def __init__(self, tunnel: int, window: ProbeWindow, timeout_ns: int) -> None:
        self.tunnel = tunnel
        self.window = window
        self.timeout_ns = timeout_ns
        self.seq = 0
        self.inflight: dict[int, int] = {}
        self.sent = self.answered = self.lost = self.late = 0

    def next_probe(self, now_ns: int) -> bytes:
        self.seq = (self.seq + 1) & 0xFFFFFFFF
        self.inflight[self.seq] = now_ns
        self.sent += 1
        return pack(REQ, self.tunnel, self.seq, now_ns)

    def on_reply(self, data: bytes, now_ns: int) -> float | None:
        msg = unpack(data)
        if not msg or msg[0] != RESP or msg[1] != self.tunnel:
            return None
        t_send = self.inflight.pop(msg[2], None)
        if t_send is None:  # already timed out, or a duplicate
            self.late += 1
            return None
        rtt = (now_ns - t_send) / 1e6
        self.window.add(rtt)
        self.answered += 1
        return rtt

    def expire(self, now_ns: int) -> int:
        dead = sorted(s for s, t in self.inflight.items() if now_ns - t >= self.timeout_ns)
        for s in dead:
            del self.inflight[s]
            self.window.add(None)
            self.lost += 1
        return len(dead)


def run_prober(
    tracker: ProbeTracker,
    local_ip: str,
    remote_ip: str,
    port: int,
    interval_ms: int,
    tos: int,
    stop: threading.Event,
    clock: Callable[[], int] = time.monotonic_ns,
) -> None:
    """Send one probe every interval from local_ip (the VTI address) to the peer's
    VTI address. The connected /30 on the VTI is what pins the probe to the tunnel."""
    interval_ns = interval_ms * 1_000_000
    while not stop.is_set():
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, tos)
            sock.bind((local_ip, 0))
            break
        except OSError:  # VTI address not there yet
            stop.wait(1.0)
    else:
        return
    next_send = clock()
    try:
        while not stop.is_set():
            now = clock()
            if now >= next_send:
                try:
                    sock.sendto(tracker.next_probe(now), (remote_ip, port))
                except OSError:  # e.g. VTI down: it times out and counts as lost
                    pass
                next_send += interval_ns
            tracker.expire(now)
            wait = max(0.0, (next_send - clock()) / 1e9)
            ready, _, _ = select.select([sock], [], [], wait)
            if ready:
                data, _ = sock.recvfrom(64)
                tracker.on_reply(data, clock())
    finally:
        sock.close()


def run_responder(port: int, tos: int, stop: threading.Event) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, tos)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("0.0.0.0", port))
    try:
        responder(sock, None, stop)
    finally:
        sock.close()
