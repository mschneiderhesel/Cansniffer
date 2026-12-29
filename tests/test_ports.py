from types import SimpleNamespace

from serial.tools import list_ports

from cansniffer.capture import serial_ports


def test_ports_canable_first(monkeypatch):
    def port(device, vid=None, pid=None):
        return SimpleNamespace(device=device, description="n/a", vid=vid, pid=pid)
    monkeypatch.setattr(list_ports, "comports", lambda: [
        port("/dev/cu.Bluetooth-Incoming-Port"),
        port("/dev/cu.usbmodem1", 0x2341, 0x0043),
        port("/dev/cu.usbmodem2", 0xAD50, 0x60C4),
    ])
    assert [p["device"] for p in serial_ports()] == [
        "/dev/cu.usbmodem2", "/dev/cu.usbmodem1", "/dev/cu.Bluetooth-Incoming-Port"]
