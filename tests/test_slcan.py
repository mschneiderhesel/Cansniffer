"""slcan gegen nachgebaute Adapter: CANable (kennt M1/O, ignoriert L) und klassisch (kennt L)."""
import time
from types import SimpleNamespace

import pytest
import serial
from serial.tools import list_ports

from cansniffer import capture as capmod
from cansniffer.capture import Capture
from cansniffer.db import Store

RATES = {"S0": 10000, "S1": 20000, "S2": 50000, "S3": 100000, "S4": 125000, "S5": 250000, "S6": 500000, "S8": 1000000}


class FakeAdapter:
    def __init__(self, bus_rate, canable=True):
        self.bus_rate, self.canable = bus_rate, canable
        self.rate, self.silent, self.is_on = None, False, False
        self.out = bytearray()
        self.opened = []  # (Bitrate, stumm) bei jedem Öffnen
        self.last = 0.0
        self.timeout = 0.001

    def _open(self, silent):
        self.is_on = True
        self.opened.append((self.rate, silent))

    def write(self, raw):
        for cmd in raw.decode().split("\r"):
            if cmd == "C":
                self.is_on = False
            elif cmd in RATES:
                self.rate = RATES[cmd]
            elif cmd == "V":
                self.out += b"b158aa7 https://github.com/normaldotcom/canable-fw.git\r" if self.canable else b"V1013\r"
            elif cmd in ("M0", "M1") and self.canable and not self.is_on:
                self.silent = cmd == "M1"
            elif cmd == "O":
                self._open(self.silent)
            elif cmd == "L" and not self.canable:
                self._open(True)

    @property
    def in_waiting(self):
        if self.is_on and self.rate == self.bus_rate and time.time() - self.last > 0.01:
            self.last = time.time()
            self.out += b"t10120102\r"
        return len(self.out)

    def read(self, n):
        if not self.in_waiting:
            time.sleep(0.001)
        data, self.out = bytes(self.out[:n]), self.out[n:]
        return data

    def flush(self): pass
    def close(self): pass
    def reset_input_buffer(self): self.out.clear()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    def _setup(adapter):
        monkeypatch.setattr(serial, "serial_for_url", lambda *a, **k: adapter)
        monkeypatch.setattr(list_ports, "comports", lambda: [
            SimpleNamespace(device="/dev/cu.x", description="", vid=1, pid=1)])
        monkeypatch.setattr("can.interfaces.slcan.slcanBus._SLEEP_AFTER_SERIAL_OPEN", 0)
        monkeypatch.setattr("time.sleep", lambda s, _s=time.sleep: _s(min(s, 0.05)))
        monkeypatch.setattr(capmod, "SCAN_SECONDS", 0.3)
        return Capture(Store(tmp_path / "t.db"))
    return _setup


def wait(cond, seconds=8):
    end = time.time() + seconds
    while not cond() and time.time() < end:
        time.sleep(0.02)
    assert cond()


@pytest.mark.parametrize("canable", [True, False])
def test_listen_only_receives(setup, canable):
    dev = FakeAdapter(250000, canable)
    cap = setup(dev)
    cap.open("slcan", "/dev/tty.x", 250000, True)
    wait(lambda: cap.frame_count > 3)
    cap.close()
    assert cap.recent[0].id == 0x101 and cap.recent[0].data == b"\x01\x02"
    assert all(silent for _, silent in dev.opened) and not dev.is_on


def test_normal_mode_resets_silent(setup):
    dev = FakeAdapter(250000)
    dev.silent = True  # Rest einer früheren Sitzung
    cap = setup(dev)
    cap.open("slcan", "/dev/tty.x", 250000, False)
    cap.close()
    assert dev.opened and not any(silent for _, silent in dev.opened)


def test_scan_finds_bitrate_and_stays_open(setup):
    dev = FakeAdapter(100000)
    cap = setup(dev)
    cap.start_scan("slcan", "/dev/tty.x")
    wait(lambda: cap.scan["found"])
    assert cap.scan["found"] == 100000
    assert [c["ok"] for c in cap.scan["checks"]] == [True, True, True]
    n = cap.frame_count
    wait(lambda: cap.frame_count > n + 5)
    assert cap.is_open() and "@100000 (listen-only)" in cap.source_desc
    cap.close()
    assert all(silent for _, silent in dev.opened)


def test_scan_without_traffic_and_abort(setup):
    cap = setup(FakeAdapter(None))
    cap.start_scan("slcan", "/dev/tty.x")
    wait(lambda: not cap.scan["running"])
    assert cap.scan["found"] is None and "Kein Signal" in cap.scan["message"]
    assert [c["ok"] for c in cap.scan["checks"]] == [True, True, None]
    assert len(cap.scan["results"]) == len(capmod.SCAN_BITRATES)
    cap.start_scan("slcan", "/dev/tty.x")
    cap.close()
    assert cap.scan["message"] == "Suche abgebrochen" and not cap.is_open()


def test_scan_refuses_sources_without_listen_only(setup):
    cap = setup(FakeAdapter(None))
    for iface in ("socketcan", "pcan", "sim"):
        with pytest.raises(ValueError):
            cap.start_scan(iface, "x")


def test_check_names_missing_and_dead_stick(setup, monkeypatch):
    dev = FakeAdapter(None)
    cap = setup(dev)
    cap.start_scan("slcan", "/dev/cu.weg")
    wait(lambda: not cap.scan["running"])
    assert "nicht gefunden" in cap.scan["message"] and not dev.opened
    monkeypatch.setattr(dev, "write", lambda raw: None)
    cap.start_scan("slcan", "/dev/cu.x")
    wait(lambda: not cap.scan["running"])
    assert "antwortet nicht" in cap.scan["message"]
