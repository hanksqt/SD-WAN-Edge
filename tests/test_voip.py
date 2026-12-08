"""The VoIP tool and the MOS estimate (phase 8). No sockets except one loopback round trip."""

import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from sdwan import voip
from sdwan.cli import main
from sdwan.mos import mos

MS = 1_000_000


def stats_for(seqs, transit_ms=8.0, step_ms=20.0):
    s = voip.StreamStats(1)
    for seq in seqs:
        t_send = int(seq * step_ms * MS)
        s.add(seq, t_send, t_send + int(transit_ms * MS))
    return s


@pytest.mark.parametrize(
    ("args", "want"),
    [((8, 1, 0), 4.4), ((8, 1, 2), 4.28), ((8, 1, 5), 4.03), ((8, 1, 10), 3.49)],
)
def test_mos_checked_values(args, want):
    assert mos(*args) == want


def test_mos_is_clamped():
    assert mos(8, 1, 100) == 1.0  # R floors at 0
    assert mos(400, 50, 0) < mos(100, 5, 0) < mos(8, 1, 0)  # the long-delay branch


def test_pack_and_unpack():
    data = voip.pack(7, 42, 123456789)
    assert len(data) == 172 and data[:4] == b"VOIP"
    assert data[20:] == bytes(152)
    assert voip.unpack(data) == (7, 42, 123456789)
    assert voip.unpack(voip.pack(2**32 - 1, 2**32 - 1, 2**64 - 1, size=20)) == (
        2**32 - 1,
        2**32 - 1,
        2**64 - 1,
    )


def test_unpack_rejects_what_isnt_ours():
    assert voip.unpack(b"VOIP") is None
    assert voip.unpack(b"RTP!" + bytes(168)) is None


@pytest.mark.parametrize("size", [19, 65508])
def test_pack_size_bounds(size):
    with pytest.raises(ValueError, match="size must be 20 to 65507"):
        voip.pack(1, 1, 1, size)


def test_loss_duplicates_and_the_longest_gap():
    s = stats_for([*range(50), *range(60, 100), 70])
    snap = s.snapshot()
    assert (snap["expected"], snap["received"], snap["lost"]) == (100, 90, 10)
    assert snap["duplicates"] == 1
    assert snap["loss_pct"] == 10.0
    assert snap["max_gap_ms"] == 200.0


def test_constant_transit_has_no_jitter():
    snap = stats_for(range(100)).snapshot()
    assert snap["jitter_ms"] == 0.0
    assert snap["latency_ms"] == 8.0
    assert snap["mos"] == mos(8, 0, 0)


def test_jitter_follows_rfc3550():
    s = voip.StreamStats(1)
    s.add(0, 0, 8 * MS)
    s.add(1, 20 * MS, 20 * MS + 24 * MS)  # transit 24 ms: D = 16 ms, J = 16/16 = 1 ms
    assert s.snapshot()["jitter_ms"] == 1.0
    s.add(2, 40 * MS, 40 * MS + 24 * MS)  # D = 0: J = 1 - 1/16
    assert s.snapshot()["jitter_ms"] == round(1 - 1 / 16, 2)


def test_reordering_is_not_loss():
    snap = stats_for([0, 1, 3, 2, 4, 6, 5, 7]).snapshot()
    assert (snap["expected"], snap["lost"], snap["max_gap_ms"]) == (8, 0, 0.0)


def test_a_packet_older_than_the_first_is_ignored():
    s = stats_for([10, 11, 12, 5])
    snap = s.snapshot()
    assert (snap["first_seq"], snap["expected"], snap["received"], snap["ignored"]) == (10, 3, 3, 1)


def test_a_seq_far_ahead_is_ignored_not_allocated():
    s = stats_for([0, voip.MAX_SPAN + 5])
    assert s.snapshot()["ignored"] == 1
    assert len(s.bits) == 1


def test_an_empty_stream():
    snap = voip.StreamStats(3).snapshot()
    assert (snap["expected"], snap["received"], snap["mos"], snap["max_gap_ms"]) == (0, 0, 0.0, 0.0)


def test_receiver_keeps_streams_apart_and_resets():
    rx = voip.Receiver(max_streams=2)
    for stream in (1, 2):
        for seq in range(5):
            assert rx.handle(voip.pack(stream, seq, 0), 8 * MS)
    assert not rx.handle(voip.pack(3, 0, 0), 8 * MS)  # over the stream cap
    assert not rx.handle(b"junk", 0)
    assert [s["stream"] for s in rx.snapshot()["streams"]] == [1, 2]
    assert rx.snapshot(1)["received"] == 5
    assert rx.snapshot(9) is None
    assert rx.reset(1) == 1 and rx.reset(1) == 0
    assert rx.reset() == 1 and rx.snapshot() == {"streams": []}


@pytest.fixture
def server():
    rx = voip.Receiver()
    http = ThreadingHTTPServer(("127.0.0.1", 0), voip.make_handler(rx))
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield rx, f"http://127.0.0.1:{http.server_address[1]}"
    http.shutdown()
    http.server_close()


def call(method, url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method=method), timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_http_api(server):
    rx, base = server
    for seq in range(10):
        rx.handle(voip.pack(5, seq, 0), 8 * MS)
    assert call("GET", f"{base}/streams/5")[1]["received"] == 10
    assert call("GET", f"{base}/streams")[1]["streams"][0]["stream"] == 5
    assert call("GET", f"{base}/streams/6")[0] == 404
    assert call("GET", f"{base}/streams/99999999999")[0] == 404  # not a u32
    assert call("GET", f"{base}/metrics")[0] == 404
    assert call("DELETE", f"{base}/streams/6")[0] == 404
    assert call("DELETE", f"{base}/streams/5") == (200, {"deleted": 1})
    assert call("DELETE", f"{base}/streams") == (200, {"deleted": 0})


class FakeSock:
    def __init__(self, fail_seqs=()):
        self.sent, self.fail_seqs = [], set(fail_seqs)

    def sendto(self, data, addr):
        seq = voip.unpack(data)[1]
        if seq in self.fail_seqs:
            raise OSError(22, "Invalid argument")  # what a blackhole route gives
        self.sent.append((seq, addr))


class Clock:
    def __init__(self):
        self.t, self.sleeps = 100.0, []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(round(s, 6))
        self.t += s


def test_send_paces_and_ignores_send_errors():
    sock, clock = FakeSock(fail_seqs={3, 4}), Clock()
    sent = voip.send(
        "10.0.10.10", 5004, None, 9, pps=50, duration_s=0.2, sock=sock, clock=clock, sleep=clock.sleep
    )
    assert sent == 8
    assert [s for s, _ in sock.sent] == [0, 1, 2, 5, 6, 7, 8, 9]
    assert sock.sent[0][1] == ("10.0.10.10", 5004)
    assert clock.sleeps == [0.02] * 9 and clock.t == pytest.approx(100.18)


def test_send_catches_up_without_sleeping_when_late():
    sock, clock = FakeSock(), Clock()
    clock.t = 100.0

    def slow_clock():
        clock.t += 0.05  # every reading is 50 ms later than the last: always behind schedule
        return clock.t

    voip.send("10.0.10.10", stream=1, duration_s=0.1, sock=sock, clock=slow_clock, sleep=clock.sleep)
    assert len(sock.sent) == 5 and clock.sleeps == []


@pytest.mark.parametrize(
    ("kw", "msg"),
    [
        ({"pps": 0}, "pps and duration"),
        ({"duration_s": 0}, "pps and duration"),
        ({"stream": -1}, "stream"),
        ({"size": 10}, "size"),
    ],
)
def test_send_rejects_bad_arguments(kw, msg):
    with pytest.raises(ValueError, match=msg):
        voip.send("10.0.10.10", sock=FakeSock(), **kw)


def test_loopback_round_trip():
    rx = voip.Receiver()
    rsock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rsock.bind(("127.0.0.1", 0))
    stop = threading.Event()
    t = threading.Thread(target=voip.serve_udp, args=(rsock, rx, stop))
    t.start()
    try:
        assert voip.send("127.0.0.1", rsock.getsockname()[1], "127.0.0.1", 4, pps=200, duration_s=0.1) == 20
        for _ in range(100):
            if (rx.snapshot(4) or {}).get("received") == 20:
                break
            threading.Event().wait(0.01)
        snap = rx.snapshot(4)
        assert (snap["received"], snap["lost"]) == (20, 0)
    finally:
        stop.set()
        t.join()
        rsock.close()


def test_cli_send_bad_size_exits_2(capsys):
    assert (
        main(["voip", "send", "--dst", "127.0.0.1", "--stream", "1", "--size", "8", "--duration", "1"]) == 2
    )
    assert "size must be" in capsys.readouterr().err


def test_ports_match_the_intent():
    from fakelab import INTENT

    from sdwan.intent import IPERF_PORT, VOIP_PORT

    A = INTENT.data["app_classes"]
    assert VOIP_PORT in A["voice"]["match"]["udp_ports"]
    assert IPERF_PORT in A["bulk"]["match"]["tcp_ports"]
