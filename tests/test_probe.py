"""Probe wire format, the tracker's bookkeeping, and one loopback round trip."""

import socket
import threading

import pytest

from sdwan.agent.probe import REQ, RESP, SIZE, ProbeTracker, pack, responder, send_probe, unpack
from sdwan.agent.stats import ProbeWindow

MS = 1_000_000


def tracker(tunnel=11):
    return ProbeTracker(tunnel, ProbeWindow(25, 5), timeout_ns=1000 * MS)


def reply_to(req: bytes, tunnel=None) -> bytes:
    _, t, seq, ts = unpack(req)
    return pack(RESP, t if tunnel is None else tunnel, seq, ts)


def test_pack_unpack():
    data = pack(REQ, 11, 7, 123)
    assert len(data) == SIZE == 20 and data[:4] == b"SDWP"
    assert unpack(data) == (REQ, 11, 7, 123)
    assert unpack(data[:-1]) is None
    assert unpack(b"XXXX" + data[4:]) is None
    assert unpack(data[:5] + bytes([9]) + data[6:]) is None  # unknown kind


def test_reply_is_measured_against_our_send_time():
    tr = tracker()
    req = tr.next_probe(1_000 * MS)
    forged = pack(RESP, 11, 1, 999_999 * MS)  # an echoed timestamp is never trusted (W41)
    assert unpack(forged)[2] == unpack(req)[2]
    assert tr.on_reply(forged, 1_016 * MS) == 16.0
    assert tr.window.stats().rtt_ms == 16.0 and tr.answered == 1


def test_timeout_counts_as_lost():
    tr = tracker()
    tr.next_probe(0)
    tr.next_probe(200 * MS)
    assert tr.expire(999 * MS) == 0
    assert tr.expire(1000 * MS) == 1
    assert (tr.lost, tr.window.stats().loss_pct) == (1, 100.0)


def test_a_late_reply_after_the_timeout_is_not_an_rtt():
    tr = tracker()
    req = tr.next_probe(0)
    tr.expire(1500 * MS)
    assert tr.on_reply(reply_to(req), 1600 * MS) is None
    assert (tr.late, tr.window.stats().samples) == (1, 1)


def test_wrong_tunnel_and_duplicates_are_ignored():
    tr = tracker(11)
    req = tr.next_probe(0)
    assert tr.on_reply(reply_to(req, tunnel=12), 5 * MS) is None
    assert tr.on_reply(reply_to(req), 5 * MS) == 5.0
    assert tr.on_reply(reply_to(req), 6 * MS) is None  # duplicate
    assert (tr.answered, tr.late) == (1, 1)
    assert tr.on_reply(pack(REQ, 11, 1, 0), 7 * MS) is None  # a request, not a reply


def test_seq_wraps_at_2_32():
    tr = tracker()
    tr.seq = 0xFFFFFFFF
    req = tr.next_probe(0)
    assert unpack(req)[2] == 0
    assert tr.on_reply(reply_to(req), 3 * MS) == 3.0


@pytest.fixture
def echo():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    stop = threading.Event()
    t = threading.Thread(target=responder, args=(sock, None, stop))
    t.start()
    yield sock.getsockname()
    stop.set()
    t.join()
    sock.close()


def test_responder_and_send_probe_over_loopback(echo):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        rtt = send_probe(s, echo, tunnel=21, seq=1)
        assert rtt is not None and 0 <= rtt < 1000
        s.sendto(pack(RESP, 21, 2, 0), echo)  # the responder ignores replies
        assert send_probe(s, ("127.0.0.1", 9), tunnel=21, seq=3, timeout=0.2) is None  # nobody there
