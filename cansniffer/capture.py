"""Capture-Thread: liest Frames von python-can oder vom Simulator und schreibt sie in den Store."""
from __future__ import annotations

import collections
import queue
import random
import threading
import time
from dataclasses import dataclass

from . import gsusb
from .db import Store
from .ngt import NgtState


# Reihenfolge der Bitraten-Suche: die üblichen zuerst
SCAN_BITRATES = (250000, 125000, 500000, 1000000, 100000, 50000, 20000, 10000)
SCAN_SECONDS = 4.0
RESTORE_MAX_AGE = 24 * 3600  # s: ältere Buchungslisten aus der Aufnahme nicht mehr anzeigen


def serial_ports() -> list[dict]:
    """Serielle Ports, wahrscheinlichste zuerst: CANable, dann andere USB-Geräte, dann der Rest."""
    from serial.tools import list_ports

    from .slcan import CANABLE_IDS
    out = [{"device": p.device, "description": p.description or "", "usb": p.vid is not None,
            "canable": (p.vid, p.pid) in CANABLE_IDS} for p in list_ports.comports()]
    out.sort(key=lambda p: (not p["canable"], not p["usb"], p["device"]))
    return out


@dataclass
class Frame:
    ts: float
    id: int
    ext: bool
    data: bytes

    def to_json(self) -> dict:
        return {"ts": self.ts, "id": self.id, "ext": self.ext, "dlc": len(self.data),
                "data": self.data.hex(" ")}


class Capture:
    """Hält einen Hintergrund-Thread, der Frames liest und an Store + Abonnenten verteilt."""

    def __init__(self, store: Store):
        self.store = store
        self.session_id: int | None = None
        self.recording = False
        self.source_desc = "none"
        self._bus = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.recent: collections.deque[Frame] = collections.deque(maxlen=5000)
        self.stats: dict[int, dict] = {}
        self.subscribers: list[queue.Queue] = []
        self.sim: Simulator | None = None
        self.frame_count = 0
        self.error: str | None = None
        self.scan: dict | None = None
        self.ngt = NgtState()  # Zustand der Zapfköpfe
        self.listen_only = True  # wird beim Öffnen gesetzt; steuert, ob send() erlaubt ist
        self.sent: collections.deque[Frame] = collections.deque(maxlen=200)

    # --- Quelle --------------------------------------------------------
    def open(self, interface: str, channel: str, bitrate: int, listen_only: bool = True) -> None:
        self.close()
        self._stop.clear()
        if interface == "sim":
            self.ngt.reset()
        else:
            self._resume_heads()
        error = None
        self.scan = None
        if interface == "sim":
            self.sim = Simulator()
            self.source_desc = "Simulator"
            self.listen_only = False  # im Simulator ist Senden gefahrlos
            self._thread = threading.Thread(target=self._run_sim, daemon=True)
        else:
            self.listen_only = listen_only
            if interface in ("gs_usb", "slcan"):
                self._bus = self._open_passive_capable(interface, channel, bitrate, listen_only)
                if interface == "slcan" and not self._bus.firmware:
                    error = "Adapter antwortet nicht auf die Versionsabfrage – richtiger Port?"
            else:
                import can  # lazy, damit die App auch ohne python-can importierbar bleibt
                kwargs = {"interface": interface, "channel": channel, "bitrate": bitrate}
                if interface in ("socketcan", "pcan"):
                    kwargs["receive_own_messages"] = False
                self._bus = can.Bus(**kwargs)
            # Nur behaupten, was hier wirklich gesetzt wird (socketcan: per "ip link" einstellen)
            passive = listen_only and interface in ("slcan", "gs_usb")
            self.source_desc = f"{interface}:{channel}@{bitrate}" + (" (listen-only)" if passive else "")
            self._thread = threading.Thread(target=self._run_bus, daemon=True)
        self.error = error
        self._thread.start()

    def _resume_heads(self) -> None:
        """Letzten bekannten Stand der Köpfe weiter anzeigen, nach einem Serverstart aus der Aufnahme."""
        if self.ngt.open is None:
            for ts, can_id, data in self.store.head_state_frames(time.time() - RESTORE_MAX_AGE):
                self.ngt.feed(Frame(ts, can_id, False, data))
        self.ngt.hold()

    @staticmethod
    def _open_passive_capable(interface: str, channel: str, bitrate: int, listen_only: bool):
        if interface == "gs_usb":
            return gsusb.open_bus(channel, bitrate, listen_only)
        from .slcan import SlcanBus
        return SlcanBus(channel, bitrate, listen_only)

    def start_scan(self, interface: str, channel: str) -> None:
        """Stick prüfen, dann alle gängigen Bitraten durchprobieren, immer Listen-only.

        Es wird nichts auf den Bus gesendet. Bei Erfolg bleibt die Quelle offen."""
        if interface not in ("slcan", "gs_usb"):
            # Mit falscher Bitrate aktiv teilnehmen würde den Bus stören
            raise ValueError("Bitrate suchen geht nur mit slcan und gs_usb, weil nur dort Listen-only sicher gesetzt wird")
        if self.recording:
            raise ValueError("Erst die Aufnahme stoppen")
        self.close()
        self._stop.clear()
        self._resume_heads()
        self.error = None
        self.listen_only = True  # die Suche hört nur ab
        self.source_desc = f"{interface}:{channel} – Bitrate wird gesucht"
        self.scan = {"running": True, "bitrate": None, "found": None, "results": [], "checks": [],
                     "message": "Stick wird geprüft"}
        self._thread = threading.Thread(target=self._run_scan, args=(interface, channel), daemon=True)
        self._thread.start()

    def _run_scan(self, interface: str, channel: str) -> None:
        scan = self.scan
        try:
            if not self._check_adapter(interface, channel):
                scan["message"] = "Stick nicht gefunden: anderes USB-Kabel (Datenkabel) oder andere Buchse probieren, dann ↻"
                return
            for i, rate in enumerate(SCAN_BITRATES):
                if self._stop.is_set():
                    break
                scan["bitrate"] = rate
                scan["message"] = f"Teste {rate // 1000}k ({i + 1}/{len(SCAN_BITRATES)}) – jetzt Tasten drücken"
                try:
                    frames, errors = self._listen(interface, channel, rate)
                except ValueError:  # diese Rate kann der Adapter nicht einstellen
                    scan["results"].append({"bitrate": rate, "frames": 0, "errors": 0, "unsupported": True})
                    continue
                if not scan["results"]:
                    self._check_reply(interface)
                scan["results"].append({"bitrate": rate, "frames": len(frames), "errors": errors})
                if frames:  # gültige Prüfsumme auf dem Bus: die Bitrate stimmt
                    scan["found"] = rate
                    scan["message"] = f"Gefunden: {rate // 1000}k – Quelle ist offen (listen-only)"
                    self._check("Anschluss am Bus", True, "lesbare Frames kommen an, CH und CL stimmen")
                    self.source_desc = f"{interface}:{channel}@{rate} (listen-only)"
                    for f in frames:
                        self._dispatch(f)
                    break
            else:
                self._judge_wiring(interface)
            if self._stop.is_set() and not scan["found"]:
                scan["message"] = "Suche abgebrochen"
        except Exception as e:
            scan["message"] = "Suche fehlgeschlagen"
            self.error = f"{type(e).__name__}: {e}"
        finally:
            if not scan["found"]:
                self._shutdown_bus()
                self.source_desc = "none"
            scan["running"] = False
        if scan["found"]:
            self._run_bus()

    def _check(self, name: str, ok: bool | None, text: str) -> None:
        """Ergebnis für die Prüfliste; ok=None heißt: lässt sich nicht feststellen."""
        self.scan["checks"].append({"name": name, "ok": ok, "text": text})

    def _check_adapter(self, interface: str, channel: str) -> bool:
        if interface == "gs_usb":
            found = gsusb.count_devices() > 0
        else:
            from .slcan import canonical_port
            found = canonical_port(channel) in [p["device"] for p in serial_ports()]
        self._check("Stick am USB", found, "gefunden" if found else "nicht gefunden")
        return found

    def _check_reply(self, interface: str) -> None:
        if interface == "gs_usb":
            self._check("Stick antwortet", True, "CAN-Teil gestartet, listen-only")
        elif self._bus.firmware:
            self._check("Stick antwortet", True, f"Firmware: {self._bus.firmware[:80]}")
        else:
            self._check("Stick antwortet", False, "keine Antwort – aus- und einstecken, richtigen Port wählen")

    def _judge_wiring(self, interface: str) -> None:
        """Nichts Lesbares gefunden: so weit eingrenzen, wie es der Adapter hergibt."""
        noisy = [f"{r['bitrate'] // 1000}k" for r in self.scan["results"] if r["errors"]]
        if any(c["ok"] is False for c in self.scan["checks"]):
            self._check("Anschluss am Bus", None, "nicht prüfbar, solange der Stick nicht antwortet")
            hint = "Der Stick antwortet nicht: aus- und einstecken, dann erneut prüfen."
        elif noisy:
            self._check("Anschluss am Bus", False, f"Signal da, aber nicht lesbar (Busfehler bei {', '.join(noisy)})")
            hint = "Es ist ein Signal da: Anlage aus, CH und CL tauschen, erneut prüfen."
        elif interface == "gs_usb":
            self._check("Anschluss am Bus", False, "kein Signal und keine Busfehler")
            hint = "Kein Signal: Adern CH, CL und GND prüfen. Beim Suchen Tasten drücken."
        else:
            self._check("Anschluss am Bus", None, "kein Frame; slcan-Firmware meldet keine Busfehler")
            hint = "Kein Signal erkannt: Adern prüfen, Anlage aus, CH und CL tauschen, erneut prüfen und Tasten drücken."
        self.scan["message"] = "Keine Bitrate gefunden. " + hint

    def _listen(self, interface: str, channel: str, rate: int) -> tuple[list[Frame], int]:
        """Eine Bitrate abhören, bis drei gültige Frames da sind oder die Zeit um ist."""
        if interface == "slcan" and self._bus is not None:
            self._bus.retune(rate)
        else:
            self._shutdown_bus()
            self._bus = self._open_passive_capable(interface, channel, rate, True)
        frames, errors, end = [], 0, time.time() + SCAN_SECONDS
        while len(frames) < 3 and time.time() < end and not self._stop.is_set():
            msg = self._bus.recv(timeout=0.2)
            if msg is None:
                continue
            if msg.is_error_frame:
                errors += 1
            else:
                frames.append(self._to_frame(msg))
        return frames, errors

    @staticmethod
    def _to_frame(msg) -> Frame:
        return Frame(msg.timestamp or time.time(), msg.arbitration_id, msg.is_extended_id, bytes(msg.data))

    def _shutdown_bus(self) -> None:
        if self._bus is not None:
            try:
                self._bus.shutdown()
            except Exception:
                pass
        self._bus = None

    def close(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        self._shutdown_bus()
        if self.sim is not None:
            self.ngt.reset()  # Simulierte Zustände nicht mit der Anlage vermischen
        self.sim = None
        self.source_desc = "none"

    def is_open(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def can_send(self) -> bool:
        """Senden ist nur erlaubt, wenn eine Quelle offen und nicht listen-only ist."""
        return self.is_open() and not self.listen_only

    # --- Senden (standardmäßig gesperrt) -------------------------------
    def send(self, can_id: int, data: bytes, ext: bool = False) -> Frame:
        """Einen einzelnen Frame auf den Bus schicken. Bewusst eng gehalten:

        Es wird nichts von selbst gesendet; nur auf ausdrücklichen Aufruf.
        Bei listen-only und bei geschlossener Quelle wird abgelehnt, nie stillschweigend.
        """
        if not isinstance(data, (bytes, bytearray)) or len(data) > 8:
            raise ValueError("Daten müssen 0–8 Bytes sein")
        if not 0 <= can_id <= (0x1FFFFFFF if ext else 0x7FF):
            raise ValueError("CAN-ID außerhalb des gültigen Bereichs")
        f = Frame(time.time(), can_id, ext, bytes(data))
        if self.sim is not None:  # im Simulator den Frame nur einspeisen, kein echter Bus
            self.sent.append(f)
            self._dispatch(f)
            return f
        if not self.is_open() or self._bus is None:
            raise RuntimeError("Keine Quelle offen")
        if self.listen_only:
            raise RuntimeError("Quelle ist listen-only – zum Senden ohne Listen-only neu öffnen")
        import can
        self._bus.send(can.Message(arbitration_id=can_id, is_extended_id=ext, data=bytes(data)), timeout=1.0)
        self.sent.append(f)
        self._dispatch(f, own=True)  # im Log sichtbar machen
        return f

    # --- Aufnahme ------------------------------------------------------
    def start_recording(self, name: str, note: str = "") -> int:
        self.session_id = self.store.new_session(name, note)
        self.recording = True
        return self.session_id

    def stop_recording(self) -> None:
        self.recording = False
        self.store.flush()

    # --- Verteilung ----------------------------------------------------
    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=20000)
        self.subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        if q in self.subscribers:
            self.subscribers.remove(q)

    def _dispatch(self, f: Frame, own: bool = False) -> None:
        self.frame_count += 1
        if not own:  # selbst Gesendetes sagt nichts über den Zustand der Anlage
            self.ngt.feed(f)
        self.recent.append(f)
        st = self.stats.setdefault(f.id, {"count": 0, "dlc": len(f.data), "last": None,
                                          "last_ts": 0.0, "min_dt": None, "first_ts": f.ts})
        if st["last_ts"]:
            dt = f.ts - st["last_ts"]
            st["min_dt"] = dt if st["min_dt"] is None else min(st["min_dt"], dt)
        st["count"] += 1
        st["dlc"] = len(f.data)
        st["last"] = f.data.hex(" ")
        st["last_ts"] = f.ts
        if self.recording and self.session_id is not None:
            self.store.add_frame(self.session_id, f.ts, f.id, f.ext, f.data)
        for q in list(self.subscribers):
            try:
                q.put_nowait(f)
            except queue.Full:  # Browser zu langsam: ältesten Frame opfern, Anzeige bleibt aktuell
                try:
                    q.get_nowait()
                    q.put_nowait(f)
                except (queue.Empty, queue.Full):
                    pass

    def _run_bus(self) -> None:
        bus_errors = 0
        try:
            while not self._stop.is_set():
                msg = self._bus.recv(timeout=0.2)
                if msg is None:
                    continue
                if msg.is_error_frame:  # Statusmeldung des Adapters, kein Frame vom Bus
                    bus_errors += 1
                    self.error = f"{bus_errors} Busfehler – Bitrate und Verkabelung prüfen"
                    continue
                self._dispatch(self._to_frame(msg))
        except Exception as e:  # pragma: no cover
            self.error = f"{type(e).__name__}: {e}"
        finally:
            self.store.flush()

    def _run_sim(self) -> None:
        assert self.sim is not None
        while not self._stop.is_set():
            for f in self.sim.tick():
                self._dispatch(f)
            time.sleep(0.01)
        self.store.flush()


class Simulator:
    """Fiktiver NGT-Bus mit 10 Köpfen – nur zum Testen der Oberfläche.

    Erfundenes Protokoll:
      0x100+head : Heartbeat alle 200 ms   [head, status, counter, 0, 0, 0, 0, xor]
      0x200+head : Tastendruck             [head, page, key, 0x01, 0, 0, 0, xor]
      0x300+head : Zapfstatus              [head, ml_lo, ml_hi, state, 0, 0, 0, xor]
      0x700      : Konfig-Burst beim Boot  [head, seq, ascii x6]
    """

    def __init__(self, heads: int = 10):
        self.heads = heads
        self.counter = [0] * (heads + 1)
        self.next_hb = {h: time.time() + random.random() * 0.2 for h in range(1, heads + 1)}
        self.pending: list[Frame] = []
        self.pour: dict[int, dict] = {}

    @staticmethod
    def _xor(b: bytes) -> int:
        x = 0
        for v in b:
            x ^= v
        return x

    def _frame(self, can_id: int, payload: list[int]) -> Frame:
        body = bytes(payload[:7])
        return Frame(time.time(), can_id, False, body + bytes([self._xor(body)]))

    def tick(self) -> list[Frame]:
        out: list[Frame] = []
        now = time.time()
        for h in range(1, self.heads + 1):
            if now >= self.next_hb[h]:
                self.counter[h] = (self.counter[h] + 1) & 0xFF
                status = 0x02 if h in self.pour else 0x01
                out.append(self._frame(0x100 + h, [h, status, self.counter[h], 0, 0, 0, 0]))
                self.next_hb[h] = now + 0.2
        for h, p in list(self.pour.items()):
            if now - p["last"] >= 0.1:
                p["ml"] = min(p["target"], p["ml"] + 10)
                p["last"] = now
                state = 2 if p["ml"] < p["target"] else 3
                out.append(self._frame(0x300 + h, [h, p["ml"] & 0xFF, p["ml"] >> 8, state, 0, 0, 0]))
                if state == 3:
                    del self.pour[h]
        out.extend(self.pending)
        self.pending.clear()
        return out

    def press(self, head: int, key: int, page: int = 1) -> None:
        self.pending.append(self._frame(0x200 + head, [head, page, key, 1, 0, 0, 0]))
        self.pour[head] = {"ml": 0, "target": 100 * key, "last": time.time()}

    def boot(self) -> None:
        for h in range(1, self.heads + 1):
            labels = [f"PILS 0,{k}L".ljust(12)[:12] for k in (3, 5)]
            text = "".join(labels).encode("ascii")
            for seq, i in enumerate(range(0, len(text), 6)):
                chunk = list(text[i:i + 6])
                self.pending.append(Frame(time.time(), 0x700, False, bytes([h, seq] + chunk)))
