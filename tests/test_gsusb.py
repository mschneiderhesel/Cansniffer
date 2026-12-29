"""gs_usb gegen ein nachgebautes USB-Gerät: Listen-only-Flag, Zeitstempel, Fehlerframes."""
import struct
import time

import can
import pytest
import usb.core

import can.interfaces.gs_usb as backend
from cansniffer.capture import Capture
from cansniffer.db import Store

LISTEN_ONLY, HW_TIMESTAMP = 1, 1 << 4


class FakeUsb:
    def __init__(self, feature=LISTEN_ONLY | HW_TIMESTAMP):
        self.feature = feature
        self.starts = []
        self.rx = [(0x101, b"\x01\x02"), (0x20000004, bytes(8))]  # Datenframe, Fehlerframe

    def reset(self): pass
    def is_kernel_driver_active(self, _): return False

    def ctrl_transfer(self, rtype, req, val, idx, data):
        if rtype == 0xC1:  # Fähigkeiten: feature, fclk, tseg1, tseg2, sjw, brp
            return struct.pack("<10I", self.feature, 48_000_000, 1, 16, 1, 8, 4, 1, 1024, 1)
        if req == 2:
            mode, flags = struct.unpack("<2I", data)
            if mode == 1:
                self.starts.append(flags)

    def read(self, ep, size, timeout):
        if not self.rx:
            time.sleep(0.01)
            raise usb.core.USBError("timeout")
        assert size == 20  # ohne Hardware-Zeitstempel
        cid, data = self.rx.pop(0)
        return struct.pack("<2I4B8s", 0xFFFFFFFF, cid, len(data), 0, 0, 0, data)


@pytest.fixture
def run(tmp_path, monkeypatch):
    def _run(dev, listen_only):
        monkeypatch.setattr(backend, "_find_gs_usb_devices", lambda **_: [dev])
        cap = Capture(Store(tmp_path / "t.db"))
        cap.open("gs_usb", "0", 250000, listen_only)
        time.sleep(0.2)
        cap.close()
        return cap
    return _run


def test_listen_only_and_clock(run):
    dev = FakeUsb()
    cap = run(dev, True)
    assert dev.starts and all(f == LISTEN_ONLY for f in dev.starts)  # auch beim Schließen
    assert [f.id for f in cap.recent] == [0x101]
    assert abs(cap.recent[0].ts - time.time()) < 5
    assert "1 Busfehler" in cap.error


def test_normal_mode(run):
    dev = FakeUsb()
    run(dev, False)
    assert dev.starts and all(f == 0 for f in dev.starts)


def test_refuses_without_listen_only_support(run):
    dev = FakeUsb(feature=HW_TIMESTAMP)
    with pytest.raises(can.CanInitializationError):
        run(dev, True)
    assert not dev.starts


def test_scan_reports_bus_errors(tmp_path, monkeypatch):
    dev = FakeUsb()
    dev.rx = [(0x20000004, bytes(8))]
    monkeypatch.setattr(backend, "_find_gs_usb_devices", lambda **_: [dev])
    monkeypatch.setattr("cansniffer.capture.SCAN_SECONDS", 0.05)
    cap = Capture(Store(tmp_path / "t.db"))
    cap.start_scan("gs_usb", "0")
    cap._thread.join(10)
    assert cap.error is None
    assert len(cap.scan["results"]) == 8 and "ein Signal da" in cap.scan["message"]
    assert all(f == LISTEN_ONLY for f in dev.starts)
