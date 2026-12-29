import threading
import time

from cansniffer import analysis
from cansniffer.db import Store


def test_no_frames_lost_while_reading(tmp_path):
    s = Store(tmp_path / "t.db")
    sid = s.new_session("x")
    stop = threading.Event()

    def read():
        while not stop.is_set():
            s.frames(sid, limit=1)

    readers = [threading.Thread(target=read) for _ in range(2)]
    for r in readers:
        r.start()
    n = 4000
    for i in range(n):
        s.add_frame(sid, float(i), 1, False, b"\x01")
        time.sleep(0.0002)
    stop.set()
    for r in readers:
        r.join()
    assert [f["ts"] for f in s.frames(sid)] == [float(i) for i in range(n)]


def test_analysis_beyond_100k_frames(tmp_path):
    s = Store(tmp_path / "t.db")
    sid = s.new_session("x")
    n = 120_000
    for i in range(n):
        s.add_frame(sid, 1000 + i / 1000, 0x100, False, bytes([i & 0xFF, 7]))
    s.add_frame(sid, 1119.5, 0x205, False, b"\x02\x05")
    m = s.add_marker(sid, "Taste 5", 2, 5, ts=1119.5)
    window = lambda *a, **k: s.frames(sid, *a, **k)

    st = {r["id"]: r for r in analysis.id_stats(s.iter_frames(sid))}
    assert st[0x100]["count"] == n and st[0x100]["mean_dt_ms"] == 1.0
    assert [b["kind"] for b in st[0x100]["bytes"]] == ["counter", "const"]

    hits = analysis.window_analysis(window, s.id_rates(sid), [m])[0]["candidates"]
    assert [h["id"] for h in hits] == [0x205]
    assert analysis.compare_markers(window, m, m, 0x205)["ok"]
    dec = {0x205: {"name": "Taste", "layout": [{"name": "kopf", "pos": 0}, {"name": "taste", "pos": 1}]}}
    assert analysis.validate_markers(window, [m], dec)[0]["status"] == "ok"


def test_decoder_cache_is_refreshed(tmp_path):
    s = Store(tmp_path / "t.db")
    assert s.decoders() == {}
    s.set_decoder(1, "a", [])
    assert s.decoders()[1]["name"] == "a"
    s.delete_decoder(1)
    assert s.decoders() == {}


def test_rates_outside_markers(tmp_path):
    s = Store(tmp_path / "t.db")
    sid = s.new_session("x")
    for i in range(101):
        s.add_frame(sid, 1000 + i / 10, 0x100, False, b"\x01")
    s.add_frame(sid, 1004.05, 0x205, False, b"\x05")
    rates = s.id_rates(sid, [(1003, 1004.5), (1004, 1005)])  # überlappend
    assert rates[0x205] == 0
    assert abs(rates[0x100] - 10) < 0.3
    assert s.id_rates(sid, [(0, 2000)])[0x205] > 0  # nichts zum Vergleichen übrig
