"""NGT-Schankbus: aus den Live-Frames den Zustand je Zapfkopf ableiten (nur lesend).

Alle Nachrichten sind ASCII. Tasten sind dreistellig hexadezimal, 30 je Kopf (Kopf 1: 001–01E):

  0FA 'KA00000', dann 'KA' + Taste + Anzahl(2 hex)   komplette Liste der offenen Portionen, nur bei Änderung
  0FA 'SF' + Taste + Wert(2 hex)                     Fortschritt eines Zapfvorgangs, endet knapp unter 0x50
  001–010 'TA' + Taste + 0/1                         Tastendruck am Kopf
  18x/28x/38x/28x/38x/28x/48x                        Statusblock: Länge, 'ST' + erste Taste + 15 × 2 Zeichen, Summe

Die Klartextnamen stehen in linien.json, erzeugt aus dem Konfig-Export der Anlage:
  python -m cansniffer.ngt /pfad/zu/linie.xml
"""
from __future__ import annotations

import collections
import json
import re
import time
from pathlib import Path

KEYS_PER_HEAD = 30
HEADS = range(1, 17)
CONFIG_OFFSET = 510     # Taste in linie.xml = Taste auf dem Bus + 510
KA_SETTLE = 0.3         # s Ruhe, dann ist eine KA-Liste vollständig
POUR_TIMEOUT = 10.0     # s ohne SF: Zapfvorgang nicht mehr anzeigen, falls der Statusblock fehlte
STATUS = {"00": "frei", "04": "bereit", "08": "zapft"}


def head_of(key: int) -> int:
    return (key - 1) // KEYS_PER_HEAD + 1


def names_from_xml(path: str | Path) -> dict[str, str]:
    """Tastennamen aus linie.xml lesen; Platzhalter wie „Linie 511“ entfallen."""
    text = Path(path).read_bytes().decode("cp1252", "replace")
    names = {}
    for num, name in re.findall(r'<Linie Taste="(\d+)">.*?<Name>\s*(.*?)\s*</Name>', text, re.S):
        key = int(num) - CONFIG_OFFSET
        if 1 <= key < HEADS.stop * KEYS_PER_HEAD - KEYS_PER_HEAD and name and not re.fullmatch(r"Linie \d+", name):
            names[f"{key:03X}"] = name
    return names


class NgtState:
    def __init__(self, names: dict[str, str] | None = None):
        self.names = names or {}
        self.reset()

    def reset(self) -> None:
        self.open: dict[int, int] | None = None   # None: noch keine Liste gesehen
        self.list_ts: float | None = None         # Zeitpunkt dieser Liste
        self.stale = False                        # True: seitdem war die Quelle unterbrochen
        self._round: dict[int, int] | None = None
        self._round_ts = 0.0
        self.status: dict[int, str] = {}
        self.pours: dict[int, tuple[int, float]] = {}
        self._blocks: dict[int, str] = {}
        self.presses: collections.deque[dict] = collections.deque(maxlen=20)

    def hold(self) -> None:
        """Quelle wird unterbrochen: letzten Stand behalten, aber als alt kennzeichnen.

        Die Anlage sendet die Liste nur bei Änderungen; ein Löschen ließe die Anzeige lange leer."""
        self._settle(time.time())
        self._round = None
        self._blocks.clear()
        self.pours.clear()
        # In Lücken fehlen Statusblöcke: nur behalten, was laut Liste wirklich offen ist
        self.status = {k: c for k, c in self.status.items() if c != "08" and (self.open or {}).get(k)}
        self.stale = self.open is not None

    def feed(self, f) -> None:
        if f.ext:
            return
        text = f.data.decode("latin1")
        try:
            if f.id == 0x0FA and text.startswith("KA"):
                self._feed_ka(int(text[2:5], 16), int(text[5:], 16), f.ts)
            elif f.id == 0x0FA and text.startswith("SF"):
                self.pours[int(text[2:5], 16)] = (int(text[5:], 16), f.ts)
            elif 0x001 <= f.id <= 0x010 and text.startswith("TA") and text[5:] == "0":
                self.presses.append({"ts": f.ts, "key": int(text[2:5], 16)})
            elif 0x181 <= f.id <= 0x490 and 0x81 <= f.id & 0xFF <= 0x90:
                self._feed_block(f.id >> 8, f.id & 0xFF, text)
        except ValueError:
            pass  # unbekanntes Format: lieber nichts anzeigen als etwas Falsches

    def _feed_ka(self, key: int, count: int, ts: float) -> None:
        if key == 0:
            self._settle(ts, force=True)
            self._round = {}
        elif self._round is not None:
            self._round[key] = count
        self._round_ts = ts

    def _settle(self, now: float, force: bool = False) -> None:
        if self._round is not None and (force or now - self._round_ts > KA_SETTLE):
            self.open, self._round = self._round, None
            self.list_ts, self.stale = self._round_ts, False

    def _feed_block(self, part: int, dev: int, text: str) -> None:
        if part == 1:
            self._blocks[dev] = ""
        elif dev in self._blocks and part in (2, 3):
            self._blocks[dev] += text
        elif part == 4 and dev in self._blocks:
            body = self._blocks.pop(dev)
            if len(body) != 35 or not body.startswith("ST") or sum(body.encode("latin1")) != int(text, 16):
                return  # unvollständig oder Prüfsumme falsch
            first = int(body[2:5], 16)
            for i in range(15):
                code = body[5 + 2 * i:7 + 2 * i]
                self.status[first + i] = code
                if code != "08":
                    self.pours.pop(first + i, None)

    def snapshot(self, now: float | None = None) -> dict:
        now = now or time.time()
        self._settle(now)
        open_items = self.open or {}
        pours = {k: v for k, (v, ts) in list(self.pours.items()) if now - ts < POUR_TIMEOUT}
        heads = [{"head": h, "device": f"{0x80 + h:02X}", "items": [],
                  "keys": [{"key": k, "name": n} for k, n in sorted(self.names.items()) if head_of(int(k, 16)) == h],
                  "products": [n for k, n in self.names.items() if head_of(int(k, 16)) == h]} for h in HEADS]
        shown = set(open_items) | set(pours) | {k for k, c in list(self.status.items()) if c != "00"}
        for key in sorted(shown):
            if head_of(key) not in HEADS:
                continue
            code = self.status.get(key)
            heads[head_of(key) - 1]["items"].append({
                "key": f"{key:03X}", "name": self.names.get(f"{key:03X}"),
                "open": open_items.get(key, 0) if self.open is not None else None,
                "status": "zapft" if key in pours else STATUS.get(code, f"Status {code}") if code else None,
                "progress": pours.get(key)})
        return {"list_seen": self.open is not None, "list_ts": self.list_ts, "stale": self.stale, "heads": heads,
                "presses": [{"ts": p["ts"], "head": head_of(p["key"]), "key": f"{p['key']:03X}",
                             "name": self.names.get(f"{p['key']:03X}")} for p in reversed(list(self.presses))]}


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 2:
        sys.exit("Aufruf: python -m cansniffer.ngt /pfad/zu/linie.xml")
    found = names_from_xml(sys.argv[1])
    Path("linien.json").write_text(json.dumps(found, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(found)} Tasten nach linien.json geschrieben")
