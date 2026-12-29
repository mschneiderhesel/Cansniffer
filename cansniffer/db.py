"""SQLite-Speicher für Frames, Marker, Sessions und Dekoder."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    started REAL NOT NULL,
    note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS frames (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    can_id INTEGER NOT NULL,
    ext INTEGER NOT NULL DEFAULT 0,
    dlc INTEGER NOT NULL,
    data BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_frames_session_ts ON frames(session_id, ts);
DROP INDEX IF EXISTS ix_frames_session_id;
CREATE INDEX IF NOT EXISTS ix_frames_session_canid_ts ON frames(session_id, can_id, ts);
CREATE TABLE IF NOT EXISTS markers (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    label TEXT NOT NULL,
    head INTEGER,
    key INTEGER,
    note TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_markers_session ON markers(session_id, ts);
CREATE TABLE IF NOT EXISTS decoders (
    can_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    layout TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        self._buffer: list[tuple] = []
        self._buffer_lock = threading.Lock()  # nur kurz halten: der Capture-Thread wartet darauf
        self._decoders: dict[int, dict] | None = None
        self._last_flush = time.time()

    # --- Sessions -------------------------------------------------------
    def new_session(self, name: str, note: str = "") -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO sessions(name, started, note) VALUES (?,?,?)",
                (name, time.time(), note),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def sessions(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT s.id, s.name, s.started, s.note,
                          (SELECT COUNT(*) FROM frames f WHERE f.session_id=s.id) AS frames,
                          (SELECT COUNT(*) FROM markers m WHERE m.session_id=s.id) AS markers
                   FROM sessions s ORDER BY s.id DESC"""
            ).fetchall()
        return [dict(zip(("id", "name", "started", "note", "frames", "markers"), r)) for r in rows]

    # --- Frames ---------------------------------------------------------
    def add_frame(self, session_id: int, ts: float, can_id: int, ext: bool, data: bytes):
        with self._buffer_lock:
            self._buffer.append((session_id, ts, can_id, int(ext), len(data), data))
            due = len(self._buffer) >= 200 or time.time() - self._last_flush > 0.5
        if due:
            self.flush()

    def flush(self):
        with self._lock:
            # Puffer austauschen statt leeren: Frames, die während des Schreibens
            # eintreffen, landen im neuen Puffer und gehen nicht verloren.
            with self._buffer_lock:
                batch, self._buffer = self._buffer, []
                self._last_flush = time.time()
            if not batch:
                return
            try:
                self._conn.executemany(
                    "INSERT INTO frames(session_id, ts, can_id, ext, dlc, data) VALUES (?,?,?,?,?,?)",
                    batch,
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                with self._buffer_lock:
                    self._buffer[:0] = batch
                raise

    def iter_frames(self, session_id: int, t0: float | None = None, t1: float | None = None,
                    can_id: int | None = None, limit: int | None = None) -> Iterator[dict]:
        """Frames zeitlich sortiert, einzeln gelesen – auch für sehr lange Aufnahmen.

        Eigene Verbindung (WAL), damit eine lange Auswertung die Aufnahme nicht blockiert.
        """
        self.flush()
        q = "SELECT ts, can_id, ext, dlc, data FROM frames WHERE session_id=?"
        args: list = [session_id]
        if t0 is not None:
            q += " AND ts>=?"; args.append(t0)
        if t1 is not None:
            q += " AND ts<=?"; args.append(t1)
        if can_id is not None:
            q += " AND can_id=?"; args.append(can_id)
        q += " ORDER BY ts, id"
        if limit is not None:
            q += " LIMIT ?"; args.append(limit)
        with closing(sqlite3.connect(self.path, check_same_thread=False)) as conn:
            for r in conn.execute(q, args):
                yield {"ts": r[0], "id": r[1], "ext": bool(r[2]), "dlc": r[3], "data": r[4]}

    def head_state_frames(self, since: float, last: int = 200_000) -> list[tuple[float, int, bytes]]:
        """Buchungslisten und Statusblöcke der jüngsten Frames, sitzungsübergreifend, in Empfangsreihenfolge."""
        self.flush()
        with closing(sqlite3.connect(self.path, check_same_thread=False)) as conn:
            return conn.execute(
                """SELECT ts, can_id, data FROM frames
                   WHERE id > (SELECT COALESCE(MAX(id), 0) FROM frames) - ? AND ts >= ? AND ext = 0
                     AND ((can_id = 0x0FA AND substr(CAST(data AS TEXT), 1, 2) = 'KA')
                          OR can_id BETWEEN 0x181 AND 0x490)
                   ORDER BY id""", (last, since)).fetchall()

    def frames(self, session_id: int, t0: float | None = None, t1: float | None = None,
               can_id: int | None = None, limit: int | None = None) -> list[dict]:
        return list(self.iter_frames(session_id, t0, t1, can_id, limit))

    def id_rates(self, session_id: int, exclude: list[tuple[float, float]] = ()) -> dict[int, float]:
        """Mittlere Frames pro Sekunde je CAN-ID, auf Wunsch ohne die Zeitfenster in `exclude`.

        Bleibt außerhalb der Fenster zu wenig Zeit zum Vergleichen, zählt die ganze Aufnahme."""
        self.flush()
        with closing(sqlite3.connect(self.path)) as conn:
            t0, t1 = conn.execute("SELECT MIN(ts), MAX(ts) FROM frames WHERE session_id=?",
                                  (session_id,)).fetchone()
            rows = conn.execute("SELECT can_id, COUNT(*) FROM frames WHERE session_id=? GROUP BY can_id",
                                (session_id,)).fetchall()
            if not rows:
                return {}
            inside, covered, end = Counter(), 0.0, t0
            for a, b in sorted(exclude):
                a, b = max(a, end), min(b, t1)  # Überlappungen nur einmal zählen
                if b <= a:
                    continue
                for cid, n in conn.execute("SELECT can_id, COUNT(*) FROM frames WHERE session_id=? AND ts>=? "
                                           "AND ts<? GROUP BY can_id", (session_id, a, b)):
                    inside[cid] += n
                covered += b - a
                end = b
        if t1 - t0 - covered >= 1.0:
            return {cid: (n - inside[cid]) / (t1 - t0 - covered) for cid, n in rows}
        return {cid: n / ((t1 - t0) or 1.0) for cid, n in rows}

    # --- Markers --------------------------------------------------------
    def add_marker(self, session_id: int, label: str, head: int | None = None,
                   key: int | None = None, note: str = "", ts: float | None = None) -> dict:
        ts = ts or time.time()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO markers(session_id, ts, label, head, key, note) VALUES (?,?,?,?,?,?)",
                (session_id, ts, label, head, key, note),
            )
            self._conn.commit()
        return {"id": cur.lastrowid, "session_id": session_id, "ts": ts, "label": label,
                "head": head, "key": key, "note": note}

    def markers(self, session_id: int) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, ts, label, head, key, note FROM markers WHERE session_id=? ORDER BY ts",
                (session_id,),
            ).fetchall()
        return [dict(zip(("id", "ts", "label", "head", "key", "note"), r)) for r in rows]

    def delete_marker(self, marker_id: int):
        with self._lock:
            self._conn.execute("DELETE FROM markers WHERE id=?", (marker_id,))
            self._conn.commit()

    # --- Decoders -------------------------------------------------------
    def decoders(self) -> dict[int, dict]:
        """Alle Dekoder, im Speicher gehalten (die Live-Ansicht fragt mehrmals pro Sekunde)."""
        with self._lock:
            if self._decoders is None:
                rows = self._conn.execute("SELECT can_id, name, layout FROM decoders").fetchall()
                self._decoders = {r[0]: {"name": r[1], "layout": json.loads(r[2])} for r in rows}
            return self._decoders

    def set_decoder(self, can_id: int, name: str, layout: list[dict]):
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO decoders(can_id, name, layout) VALUES (?,?,?)",
                (can_id, name, json.dumps(layout)),
            )
            self._conn.commit()
            self._decoders = None

    def delete_decoder(self, can_id: int):
        with self._lock:
            self._conn.execute("DELETE FROM decoders WHERE can_id=?", (can_id,))
            self._conn.commit()
            self._decoders = None
