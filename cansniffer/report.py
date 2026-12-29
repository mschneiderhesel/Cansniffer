"""Kompakte Zusammenfassungen, damit Claude (oder ein Mensch) nicht Einzelframes lesen muss."""
from __future__ import annotations

import time
from functools import partial

from . import analysis
from .capture import Capture
from .db import Store

# Der Marker wird erst nach dem Tastendruck am Gerät gesetzt, daher weiter zurück als voraus.
BEFORE, AFTER = 2.0, 0.5
MAX_IDS, MAX_MARKERS, MAX_CANDIDATES = 80, 40, 5


def _bytes_text(stats: list[dict]) -> str:
    kinds = {"const": lambda b: f"{b['min']:02X}", "counter": lambda b: "Zähler",
             "var": lambda b: f"var({b['distinct']}: {b['min']:02X}-{b['max']:02X})"}
    return " ".join(kinds[b["kind"]](b) for b in stats)


def _checksum_text(store: Store, sid: int, row: dict) -> str:
    # Ohne wechselnde Bytes passt fast jeder Algorithmus zufällig
    if row["count"] < 20 or all(b["kind"] == "const" for b in row["bytes"]):
        return ""
    datas = [f["data"] for f in store.iter_frames(sid, can_id=row["id"], limit=300)]
    return ", ".join(f"{r['algo']} ({r['position']})" for r in analysis.checksum_test(datas) if r["match"] > 0.95)


def marker_candidates(store: Store, sid: int, markers: list[dict]) -> list[dict]:
    """Auffällige IDs rund um die Marker, mit dekodiertem Inhalt, soweit bekannt."""
    decs = store.decoders()
    # Üblich ist, was außerhalb aller Marker passiert – sonst fallen Tasten in kurzen Aufnahmen nicht auf
    rates = store.id_rates(sid, [(m["ts"] - BEFORE, m["ts"] + AFTER) for m in store.markers(sid)])
    out = []
    for w in analysis.window_analysis(partial(store.frames, sid), rates, markers, BEFORE, AFTER):
        cands = []
        for c in w["candidates"][:MAX_CANDIDATES]:
            entry = {"id": c["id_hex"], "anzahl": c["count"], "erwartet": c["expected"],
                     "frames": c["frames"][:3]}
            if c["id"] in decs:
                entry["dekodiert"] = [analysis.decode(decs[c["id"]]["layout"], bytes.fromhex(f["data"]))
                                      for f in entry["frames"]]
            cands.append(entry)
        out.append({"marker": w["marker"], "kandidaten": cands})
    return out


def news(store: Store, capture: Capture, since: float, wait: float = 0) -> dict:
    """Neue Marker und neue IDs seit `since`. Wartet bis zu `wait` Sekunden, bis etwas da ist."""
    deadline = time.time() + wait
    while True:
        # Marker erst melden, wenn das Fenster danach vollständig aufgezeichnet ist
        until = time.time() - AFTER - 0.2
        sid = capture.session_id
        markers = [m for m in store.markers(sid) if since < m["ts"] <= until] if sid is not None else []
        ids = [f"{cid:03X}" for cid, st in list(capture.stats.items()) if since < st["first_ts"] <= until]
        if markers or ids or time.time() >= deadline:
            break
        time.sleep(0.2)
    return {"cursor": max(since, until), "session_id": sid, "neue_ids": sorted(ids),
            "neue_marker": marker_candidates(store, sid, markers[-MAX_MARKERS:]) if markers else [],
            "fehler": capture.error}


def markdown(store: Store, capture: Capture, session_id: int | None = None) -> str:
    sid = session_id if session_id is not None else capture.session_id
    out = ["# CAN-Sniffer-Bericht", "",
           f"- Quelle: {capture.source_desc} ({'offen' if capture.is_open() else 'nicht offen'})",
           f"- Aufnahme läuft: {'ja' if capture.recording else 'nein'}",
           f"- Live: {capture.frame_count} Frames, {len(capture.stats)} IDs",
           f"- Fehler: {capture.error or 'keine'}", ""]
    if sid is None:
        out += ["Keine Aufnahme gewählt – nur Live-Werte.", "", "| ID | Anzahl | letzter Frame |", "|---|---|---|"]
        out += [f"| {cid:03X} | {st['count']} | {st['last']} |" for cid, st in sorted(list(capture.stats.items()))[:MAX_IDS]]
        return "\n".join(out) + "\n"

    rows = analysis.id_stats(store.iter_frames(sid))
    markers = store.markers(sid)
    decs = store.decoders()
    out += [f"## Aufnahme #{sid}", "", f"{sum(r['count'] for r in rows)} Frames, {len(rows)} IDs, {len(markers)} Marker", "",
            "| ID | Anzahl | Ø ms | Bytes (fest / Zähler / var(Anzahl: von-bis)) | Prüfsumme | Dekoder |", "|---|---|---|---|---|---|"]
    for r in rows[:MAX_IDS]:
        name = decs[r["id"]]["name"] if r["id"] in decs else ""
        out.append(f"| {r['id_hex']} | {r['count']} | {r['mean_dt_ms'] if r['mean_dt_ms'] is not None else ''} "
                   f"| {_bytes_text(r['bytes'])} | {_checksum_text(store, sid, r)} | {name} |")
    if len(rows) > MAX_IDS:
        out.append(f"\n… {len(rows) - MAX_IDS} weitere IDs nicht gezeigt")

    out += ["", f"## Marker (Fenster −{BEFORE:g} s bis +{AFTER:g} s, nur auffällige IDs)", ""]
    if len(markers) > MAX_MARKERS:
        out.append(f"Nur die letzten {MAX_MARKERS} von {len(markers)}.\n")
    for w in marker_candidates(store, sid, markers[-MAX_MARKERS:]) if rows else []:
        m = w["marker"]
        out.append(f"- **{m['label']}** (Marker {m['id']}, Kopf {m['head']}, Taste {m['key']}"
                   + (f", Notiz: {m['note']}" if m["note"] else "") + ")")
        for c in w["kandidaten"]:
            frames = "; ".join(f"{f['dt_ms']:+d} ms: {f['data']}" for f in c["frames"])
            dec = f" → {c['dekodiert']}" if "dekodiert" in c else ""
            out.append(f"  - {c['id']} {c['anzahl']}× (erwartet {c['erwartet']}): {frames}{dec}")
        if not w["kandidaten"]:
            out.append("  - keine auffällige ID")
    if not markers:
        out.append("keine Marker")
    return "\n".join(out) + "\n"
