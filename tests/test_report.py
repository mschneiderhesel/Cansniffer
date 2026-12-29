import asyncio
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters, stdio_client

from cansniffer import mcp_server, report
from cansniffer.capture import Capture
from cansniffer.db import Store

ROOT = Path(__file__).parent.parent


def test_news_reports_marker_once(tmp_path):
    store = Store(tmp_path / "t.db")
    cap = Capture(store)
    start = time.time()
    cap.open("sim", "", 0)
    try:
        sid = cap.start_recording("x")
        time.sleep(3.2)
        cap.sim.press(2, 5)
        time.sleep(0.1)
        store.add_marker(sid, "Taste 5", 2, 5)
        first = report.news(store, cap, start, wait=0)
        assert not first["neue_marker"] and "101" in first["neue_ids"]  # Fenster noch offen
        # Wie Claude in einer Schleife abrufen: neue IDs können vor dem Marker gemeldet werden
        cursor, seen = first["cursor"], []
        while time.time() < start + 6:
            n = report.news(store, cap, cursor, wait=0.5)
            cursor = n["cursor"]
            seen += n["neue_marker"]
        assert len(seen) == 1
        assert "202" in [k["id"] for k in seen[0]["kandidaten"]]
        text = report.markdown(store, cap)
        assert "Taste 5" in text and "xor (last)" in text
    finally:
        cap.close()


def test_report_without_recording(tmp_path):
    store = Store(tmp_path / "t.db")
    assert "Keine Aufnahme" in report.markdown(store, Capture(store))
    sid = store.new_session("leer")
    store.add_marker(sid, "x")
    assert "0 Frames" in report.markdown(store, Capture(store), sid)


def test_mcp_end_to_end(tmp_path):
    """Echter Server, echter MCP-Prozess über stdio."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "CANSNIFFER_DB": str(tmp_path / "t.db"), "CANSNIFFER_PROTOCOL": str(tmp_path / "p.json"),
           "CANSNIFFER_URL": f"http://127.0.0.1:{port}"}
    app = subprocess.Popen([sys.executable, "run.py", "--host", "127.0.0.1", "--port", str(port)], cwd=ROOT, env=env)

    async def go():
        params = StdioServerParameters(command=sys.executable, args=["-m", "cansniffer.mcp_server"], env=env, cwd=ROOT)
        async with Client(stdio_client(params)) as c:
            tools = {t.name for t in (await c.list_tools()).tools}
            assert {"bericht", "neuigkeiten", "byte_diff"} <= tools
            res = await c.call_tool("bericht", {})
            assert not res.is_error and "CAN-Sniffer-Bericht" in res.content[0].text
            assert (await c.call_tool("frames", {"session_id": 1, "can_id": "xyz"})).is_error

    try:
        for _ in range(100):
            try:
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port}/api/status")
                break
            except OSError:
                time.sleep(0.1)
        asyncio.run(asyncio.wait_for(go(), 30))
    finally:
        app.terminate()
        app.wait(10)


def test_mcp_explains_missing_sniffer(monkeypatch):
    monkeypatch.setattr(mcp_server, "URL", "http://127.0.0.1:9")
    with pytest.raises(mcp_server.ToolError, match="run.py"):
        mcp_server.status()
