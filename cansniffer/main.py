"""FastAPI-App: REST + WebSocket für Live-Frames."""
from __future__ import annotations

import asyncio
import json
import os
import queue
import time
from functools import partial
from itertools import islice
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import analysis, gsusb, report
from .capture import Capture, serial_ports
from .db import Store

DB_PATH = os.environ.get("CANSNIFFER_DB", "cansniffer.db")
PROTOCOL_PATH = Path(os.environ.get("CANSNIFFER_PROTOCOL", "protocol.json"))
LINES_PATH = Path(os.environ.get("CANSNIFFER_LINES", "linien.json"))
STATIC = Path(__file__).parent / "static"

store = Store(DB_PATH)
capture = Capture(store)
if LINES_PATH.exists():  # Tastennamen der Anlage, siehe ngt.py
    capture.ngt.names = json.loads(LINES_PATH.read_text(encoding="utf-8"))


def export_protocol() -> dict:
    """Alle Dekoder als versionierbare JSON-Datei (protocol.json) schreiben."""
    doc = {"_hinweis": "CAN-Protokoll-Mapping, gepflegt vom CAN Sniffer (Dekoder-Tab). Versionierbar in Git.",
           "ids": {f"{k:03X}": v for k, v in sorted(store.decoders().items())}}
    PROTOCOL_PATH.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return doc


def import_protocol() -> int:
    """protocol.json beim Start einlesen, falls vorhanden (Datei gewinnt gegenüber DB)."""
    if not PROTOCOL_PATH.exists():
        return 0
    doc = json.loads(PROTOCOL_PATH.read_text(encoding="utf-8"))
    for k, v in doc.get("ids", {}).items():
        store.set_decoder(int(k, 16), v["name"], v["layout"])
    return len(doc.get("ids", {}))


import_protocol()
app = FastAPI(title="CAN Sniffer")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


# --- Quelle & Aufnahme ---------------------------------------------------

class OpenReq(BaseModel):
    interface: str = "slcan"      # slcan | socketcan | gs_usb | pcan | sim
    channel: str = ""
    bitrate: int = 250000
    listen_only: bool = True


@app.get("/api/ports")
def ports():
    return {"serial": serial_ports(), "gs_usb": gsusb.count_devices()}


@app.post("/api/source/open")
def source_open(req: OpenReq):
    if req.interface == "slcan" and not req.channel.strip():
        raise HTTPException(400, "Kein Port angegeben – Adapter einstecken und ↻ drücken")
    try:
        capture.open(req.interface, req.channel, req.bitrate, req.listen_only)
    except Exception as e:
        raise HTTPException(400, f"{type(e).__name__}: {e}")
    return status()


class ScanReq(BaseModel):
    interface: str = "slcan"
    channel: str = ""


@app.post("/api/source/scan")
def source_scan(req: ScanReq):
    """Bitrate suchen (nur Listen-only). Fortschritt steht in /api/status unter `scan`."""
    if req.interface == "slcan" and not req.channel.strip():
        raise HTTPException(400, "Kein Port angegeben – Adapter einstecken und ↻ drücken")
    try:
        capture.start_scan(req.interface, req.channel)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return status()


@app.post("/api/source/close")
def source_close():
    capture.stop_recording()
    capture.close()
    return status()


@app.get("/api/status")
def status():
    return {
        "open": capture.is_open(),
        "source": capture.source_desc,
        "recording": capture.recording,
        "session_id": capture.session_id,
        "frames": capture.frame_count,
        "ids": len(capture.stats),
        "error": capture.error,
        "sim": capture.sim is not None,
        "scan": capture.scan,
        "listen_only": capture.listen_only,
        "can_send": capture.can_send(),
    }


class SendReq(BaseModel):
    id: str               # CAN-ID als Hex, z.B. "0FA"
    data: str = ""        # Datenbytes als Hex, z.B. "4b413136413031"
    ext: bool = False
    confirm: bool = False  # Schutz: ohne confirm wird nicht gesendet


@app.post("/api/send")
def source_send(req: SendReq):
    """Einen einzelnen Frame senden. Nur mit confirm=true und offener Nicht-Listen-only-Quelle."""
    if not req.confirm:
        raise HTTPException(400, "Senden nicht bestätigt – confirm=true nötig")
    if not capture.is_open():
        raise HTTPException(400, "Keine Quelle offen")
    try:
        can_id = int(req.id, 16)
        data = bytes.fromhex(req.data.replace(" ", ""))
    except ValueError as e:
        raise HTTPException(400, f"Ungültige Eingabe: {e}")
    try:
        f = capture.send(can_id, data, req.ext)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, f"{type(e).__name__}: {e}")
    return {"sent": f.to_json(), "status": status()}


class RecReq(BaseModel):
    name: str
    note: str = ""


@app.post("/api/record/start")
def record_start(req: RecReq):
    if not capture.is_open():
        raise HTTPException(400, "Keine Quelle geöffnet")
    if capture.scan and capture.scan["running"]:
        raise HTTPException(400, "Bitrate wird noch gesucht")
    sid = capture.start_recording(req.name, req.note)
    return {"session_id": sid}


@app.post("/api/record/stop")
def record_stop():
    capture.stop_recording()
    return status()


@app.get("/api/sessions")
def sessions():
    return store.sessions()


# --- Live-Statistik -------------------------------------------------------

@app.get("/api/heads")
def heads():
    """Zustand der Zapfköpfe: offene Portionen, Status, Fortschritt."""
    return capture.ngt.snapshot()


@app.get("/api/live/ids")
def live_ids():
    rows = []
    for cid, st in sorted(list(capture.stats.items())):
        rows.append({"id": cid, "id_hex": f"{cid:03X}", "count": st["count"], "dlc": st["dlc"],
                     "last": st["last"],
                     "min_dt_ms": round(1000 * st["min_dt"], 1) if st["min_dt"] else None})
    return rows


@app.post("/api/live/reset")
def live_reset():
    capture.stats.clear()
    capture.frame_count = 0
    capture.recent.clear()
    return {"ok": True}


# --- Marker ---------------------------------------------------------------

class MarkerReq(BaseModel):
    label: str
    head: int | None = None
    key: int | None = None
    note: str = ""
    session_id: int | None = None


@app.post("/api/markers")
def add_marker(req: MarkerReq):
    sid = req.session_id or capture.session_id
    if sid is None:
        raise HTTPException(400, "Keine laufende Aufnahme")
    m = store.add_marker(sid, req.label, req.head, req.key, req.note)
    if capture.sim is not None and req.head and req.key:
        capture.sim.press(req.head, req.key)
    return m


@app.get("/api/markers/{session_id}")
def list_markers(session_id: int):
    return store.markers(session_id)


@app.delete("/api/markers/{marker_id}")
def del_marker(marker_id: int):
    store.delete_marker(marker_id)
    return {"ok": True}


@app.post("/api/sim/boot")
def sim_boot():
    if capture.sim is None:
        raise HTTPException(400, "Kein Simulator aktiv")
    capture.sim.boot()
    if capture.session_id is not None:
        store.add_marker(capture.session_id, "Boot (Sim)")
    return {"ok": True}


# --- Analyse --------------------------------------------------------------

@app.get("/api/analysis/{session_id}/ids")
def analysis_ids(session_id: int):
    return analysis.id_stats(store.iter_frames(session_id))


@app.get("/api/analysis/{session_id}/windows")
def analysis_windows(session_id: int, before: float = 0.5, after: float = 0.5):
    rates = store.id_rates(session_id)
    if not rates:
        return []
    return analysis.window_analysis(partial(store.frames, session_id), rates,
                                    store.markers(session_id), before, after)


@app.get("/api/analysis/{session_id}/compare")
def analysis_compare(session_id: int, a: int, b: int, can_id: int,
                     before: float = 0.5, after: float = 0.5):
    ms = {m["id"]: m for m in store.markers(session_id)}
    if a not in ms or b not in ms:
        raise HTTPException(404, "Marker nicht gefunden")
    return analysis.compare_markers(partial(store.frames, session_id), ms[a], ms[b], can_id, before, after)


@app.get("/api/analysis/{session_id}/checksum")
def analysis_checksum(session_id: int, can_id: int):
    frames = store.iter_frames(session_id, can_id=can_id, limit=10_000)  # Stichprobe genügt
    return analysis.checksum_test([f["data"] for f in frames])


@app.get("/api/analysis/{session_id}/validate")
def analysis_validate(session_id: int, before: float = 0.5, after: float = 0.5):
    """Marker gegen Dekoder prüfen: sagt der Dekoder dasselbe wie der Marker?"""
    return analysis.validate_markers(partial(store.frames, session_id), store.markers(session_id),
                                     store.decoders(), before, after)


@app.get("/api/analysis/diff")
def analysis_diff(a: int, b: int, can_id: int | None = None, limit: int = 500):
    fa, fb = store.iter_frames(a, can_id=can_id), store.iter_frames(b, can_id=can_id)
    return analysis.sequence_diff(fa, fb, limit=limit)


@app.get("/api/analysis/{session_id}/frames")
def analysis_frames(session_id: int, can_id: int | None = None, t0: float | None = None,
                    t1: float | None = None, limit: int = 2000):
    fr = store.frames(session_id, t0, t1, can_id, limit)
    return [{"ts": f["ts"], "id": f"{f['id']:03X}", "data": f["data"].hex(" "),
             "ascii": analysis.ascii_view(f["data"])} for f in fr]


@app.get("/api/export/{session_id}.csv")
def export_csv(session_id: int):
    def chunks():  # gebündelt senden, Zeile für Zeile wäre sehr langsam
        yield "ts,id,dlc,data\n"
        rows = (f"{f['ts']:.6f},{f['id']:03X},{f['dlc']},{f['data'].hex()}\n"
                for f in store.iter_frames(session_id))
        while block := "".join(islice(rows, 5000)):
            yield block
    return StreamingResponse(chunks(), media_type="text/csv; charset=utf-8")


# --- Bericht (auch für Claude, siehe mcp_server.py) ------------------------

@app.get("/api/report.md", response_class=PlainTextResponse)
def report_md(session_id: int | None = None):
    return report.markdown(store, capture, session_id)


@app.get("/api/news")
def news(since: float | None = None, wait: float = 0):
    """Neue Marker und IDs seit `since` (Unix-Zeit, ohne Angabe ab jetzt)."""
    return report.news(store, capture, time.time() if since is None else since, min(max(wait, 0), 25))


# --- Dekoder --------------------------------------------------------------

class DecoderReq(BaseModel):
    can_id: int
    name: str
    layout: list[dict]


@app.get("/api/decoders")
def decoders():
    return {f"{k:03X}": v for k, v in store.decoders().items()}


@app.post("/api/decoders")
def set_decoder(req: DecoderReq):
    store.set_decoder(req.can_id, req.name, req.layout)
    export_protocol()
    return {"ok": True, "file": str(PROTOCOL_PATH.resolve())}


@app.delete("/api/decoders/{can_id}")
def del_decoder(can_id: int):
    store.delete_decoder(can_id)
    export_protocol()
    return {"ok": True}


@app.get("/api/protocol")
def protocol():
    """Das komplette Mapping als JSON – dieselbe Datei wie protocol.json."""
    return export_protocol()


@app.get("/api/protocol.md", response_class=PlainTextResponse)
def protocol_md():
    """Lesbare Protokoll-Doku als Markdown-Tabelle pro ID."""
    out = ["# CAN-Protokoll", ""]
    for cid, v in sorted(store.decoders().items()):
        out += [f"## ID 0x{cid:03X} – {v['name']}", "", "| Byte | Feld | Typ | Bemerkung |", "|---|---|---|---|"]
        for f in v["layout"]:
            ln = f.get("len", 1)
            pos = f"{f['pos']}" if ln == 1 else f"{f['pos']}–{f['pos'] + ln - 1}"
            rem = []
            if "scale" in f: rem.append(f"×{f['scale']}")
            if "enum" in f: rem.append(", ".join(f"{k}={v2}" for k, v2 in f["enum"].items()))
            out.append(f"| {pos} | {f['name']} | {f.get('type', 'u8')} | {'; '.join(rem)} |")
        out.append("")
    return "\n".join(out)


# --- WebSocket Live ---------------------------------------------------------

@app.websocket("/ws/live")
async def ws_live(ws: WebSocket):
    await ws.accept()
    q = capture.subscribe()
    try:
        while True:
            batch = []
            try:
                while len(batch) < 5000:
                    batch.append(q.get_nowait())
            except queue.Empty:
                pass
            if batch:
                decs = store.decoders()
                payload = []
                for f in batch:
                    d = f.to_json()
                    if f.id in decs:
                        d["decoded"] = analysis.decode(decs[f.id]["layout"], f.data)
                        d["name"] = decs[f.id]["name"]
                    payload.append(d)
                await ws.send_text(json.dumps(payload))
            await asyncio.sleep(0.1)
    except WebSocketDisconnect:
        pass
    finally:
        capture.unsubscribe(q)
