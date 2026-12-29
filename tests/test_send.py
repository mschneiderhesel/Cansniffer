"""Senden: standardmäßig gesperrt, nur auf ausdrücklichen Aufruf, nie bei listen-only."""
import pytest

from cansniffer.capture import Capture
from cansniffer.db import Store


class _AliveThread:
    def is_alive(self):
        return True


def test_sim_send_injects_frame(tmp_path):
    cap = Capture(Store(tmp_path / "t.db"))
    cap.open("sim", "", 0)
    try:
        assert cap.can_send()  # im Simulator ist Senden erlaubt
        f = cap.send(0x0FA, bytes.fromhex("4b413136413031"))
        assert f.id == 0x0FA and f.data == bytes.fromhex("4b413136413031")
        assert cap.sent[-1].id == 0x0FA
    finally:
        cap.close()


def test_send_refused_when_closed(tmp_path):
    cap = Capture(Store(tmp_path / "t.db"))
    assert not cap.can_send()
    with pytest.raises(RuntimeError):
        cap.send(0x0FA, b"\x01")


def test_send_refused_when_listen_only(tmp_path):
    cap = Capture(Store(tmp_path / "t.db"))
    cap._thread = _AliveThread()  # offene Quelle vortäuschen
    cap._bus = object()
    cap.listen_only = True
    try:
        assert not cap.can_send()
        with pytest.raises(RuntimeError):
            cap.send(0x0FA, b"\x01")
    finally:
        cap._thread = None


def test_send_rejects_bad_input(tmp_path):
    cap = Capture(Store(tmp_path / "t.db"))
    cap.open("sim", "", 0)
    try:
        with pytest.raises(ValueError):
            cap.send(0x0FA, b"123456789")  # 9 Bytes
        with pytest.raises(ValueError):
            cap.send(0x800, b"\x01")       # ID zu groß für Standard-Frame
    finally:
        cap.close()


def test_send_writes_to_bus(tmp_path):
    cap = Capture(Store(tmp_path / "t.db"))
    sent = []

    class Bus:
        def send(self, msg, timeout=None):
            sent.append(msg)

    cap._bus = Bus()
    cap._thread = _AliveThread()
    cap.listen_only = False
    try:
        assert cap.can_send()
        f = cap.send(0x123, bytes.fromhex("dead"))
        assert len(sent) == 1
        assert sent[0].arbitration_id == 0x123 and bytes(sent[0].data) == b"\xde\xad"
        assert cap.sent[-1] is f
    finally:
        cap._thread = None
