"""slcan mit funktionierendem Listen-only für CANable.

python-can öffnet den Kanal bei Listen-only mit "L". Die CANable-Firmware (canable-fw, canable2-fw)
kennt diesen Befehl nicht und ignoriert ihn: der Kanal bleibt zu, es kommt nie ein Frame an.
Dort heißt es "M1" (stumm) und dann "O" (öffnen).
"""
from __future__ import annotations

import time

from can.interfaces.slcan import slcanBus

# USB-IDs von CANable-Adaptern mit slcan-Firmware
CANABLE_IDS = {(0xAD50, 0x60C4), (0x16D0, 0x117E)}


def canonical_port(channel: str) -> str:
    """Portname wie in der Port-Liste. Am Mac hat derselbe Port zwei Namen: /dev/cu.… und /dev/tty.…"""
    return channel.strip().split("@")[0].replace("/dev/tty.", "/dev/cu.")


def _is_canable_port(channel: str) -> bool:
    from serial.tools import list_ports
    name = canonical_port(channel)
    return any(p.device == name and (p.vid, p.pid) in CANABLE_IDS for p in list_ports.comports())


class SlcanBus(slcanBus):
    def __init__(self, channel: str, bitrate: int, listen_only: bool):
        self._canable: bool | None = None  # erst nach der Versionsabfrage bekannt
        self._known_port = _is_canable_port(channel)
        self.firmware = ""
        super().__init__(channel, bitrate=bitrate, listen_only=listen_only)

    def _identify(self) -> None:
        self.flush()
        self._write("V")
        end = time.time() + 0.5
        reply = ""
        while time.time() < end and not reply:
            reply = (self._read(0.1) or "").strip("\r\a ")
        self.firmware = reply or self._buffer.decode(errors="replace").strip()
        self._canable = self._known_port or "canable" in self.firmware.lower()

    def open(self) -> None:
        if self._canable is None:
            self.close()
            self._identify()
        if self._canable:
            # Der Modus bleibt im Adapter gespeichert, daher immer ausdrücklich setzen
            self._write("M1" if self._listen_only else "M0")
            self._write("O")
        else:
            super().open()

    def retune(self, bitrate: int) -> None:
        """Bitrate wechseln und alte Empfangsdaten verwerfen."""
        self.set_bitrate(bitrate)
        self.flush()
