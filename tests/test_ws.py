"""End-to-end test of the WebSocket session with a fake Gemini Live session."""
import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient

import app.live as live
from app.main import app
from app.store import LocalStore


def content(**kw):
    base = dict(interrupted=False, input_transcription=None, output_transcription=None,
                model_turn=None, turn_complete=False)
    return NS(tool_call=None, server_content=NS(**{**base, **kw}))


def tool(name, args, i="c1"):
    return NS(tool_call=NS(function_calls=[NS(id=i, name=name, args=args)]), server_content=None)


class FakeSession:
    """Turn 1: proposes a permit and tries to confirm at once (must be refused).
    Turn 2: the worker said yes, confirm succeeds."""

    def __init__(self, config):
        self.config, self.q, self.turn, self.tool_results = config, asyncio.Queue(), 0, []

    async def send_realtime_input(self, audio=None, activity_start=None, activity_end=None, **_):
        if activity_start:
            self.turn += 1
        if activity_end:
            if self.turn == 1:
                await self.q.put(content(input_transcription=NS(text="Tank 3 cleaning permit, standby Ravi")))
                await self.q.put(tool("propose_permit", {"asset_id": "TANK-3", "job": "tank cleaning",
                                                         "start_time": "today 2 pm", "standby_person": "Ravi"}))
                await self.q.put(tool("confirm_action", {"draft_id": "D1"}, "c2"))
                await self.q.put(content(output_transcription=NS(text="Permit, Tank 3, 2 baje, standby Ravi. SOP-07, INC-0412. Haan?")))
                await self.q.put(content(model_turn=NS(parts=[NS(inline_data=NS(data=b"\x00\x01" * 480))])))
            else:
                await self.q.put(tool("confirm_action", {"draft_id": "D1"}, "c3"))
                await self.q.put(content(model_turn=NS(parts=[NS(inline_data=NS(data=b"\x00\x01" * 480))])))
            await self.q.put(content(turn_complete=True))

    async def send_tool_response(self, function_responses):
        self.tool_results += [(f.name, f.response) for f in function_responses]

    async def receive(self):
        while True:
            m = await self.q.get()
            yield m
            if m.server_content and m.server_content.turn_complete:
                return


def test_permit_flow(tmp_path, monkeypatch):
    app.state.store = LocalStore(str(tmp_path / "db.json"))
    sessions = []

    @asynccontextmanager
    async def fake_connect(config):
        s = FakeSession(config)
        sessions.append(s)
        yield s

    monkeypatch.setattr(live, "live_connect", fake_connect)
    client = TestClient(app)
    token = client.post("/api/login", json={"user_id": "W-101", "pin": "1111"}).json()["token"]
    with client.websocket_connect(f"/ws/live?token={token}") as ws:
        assert json.loads(ws.receive_text())["type"] == "ready"
        events, audio = [], 0

        def turn():
            nonlocal audio
            ws.send_text(json.dumps({"type": "start"}))
            ws.send_bytes(b"\x00\x00" * 320)
            ws.send_text(json.dumps({"type": "stop"}))
            while True:
                m = ws.receive()
                if m.get("bytes"):
                    audio += 1
                    continue
                e = json.loads(m["text"])
                events.append(e)
                if e["type"] == "turn_done":
                    return

        turn()
        types = [e["type"] for e in events]
        assert "draft" in types and "latency" in types and "sources" in types
        src = next(e for e in events if e["type"] == "sources")
        assert {s["id"] for s in src["ids"]} == {"SOP-07", "INC-0412"}
        refused = [e for e in events if e["type"] == "tool" and e["name"] == "confirm_action"]
        assert refused and refused[0]["ok"] is False          # same turn: refused in code
        assert app.state.store.list("permits") == []

        turn()
        assert any(e["type"] == "action" and e.get("id") == "PR-1001" for e in events)
        permit = app.state.store.list("permits")[0]
        assert permit["status"] == "sent_to_supervisor" and permit["raised_by"] == "W-101"
        assert audio == 2

    cfg = sessions[0].config
    assert cfg["realtime_input_config"]["automatic_activity_detection"]["disabled"] is True
    assert "INC-0412" in cfg["system_instruction"] and "Ravi Kumar" in cfg["system_instruction"]


def test_approval_gate(tmp_path):
    app.state.store = store = LocalStore(str(tmp_path / "db.json"))
    store.add("near_misses", {"what": "Oil leak near Tank 2 ladder", "where": "TANK-2", "injury": "None",
                              "immediate_action": "Area cleaned", "language": "Tamil", "status": "pending_review"})
    from app.knowledge import build_system_prompt
    assert "Oil leak" not in build_system_prompt(store.list("near_misses", "approved"))
    client = TestClient(app)
    worker = {"Authorization": "Bearer " + client.post("/api/login", json={"user_id": "W-102", "pin": "2222"}).json()["token"]}
    officer = {"Authorization": "Bearer " + client.post("/api/login", json={"user_id": "O-001", "pin": "9999"}).json()["token"]}
    assert client.post("/api/near_misses/NM-0231/approve").status_code == 401           # not signed in
    assert client.post("/api/near_misses/NM-0231/approve", headers=worker).status_code == 403  # worker can't approve
    assert client.get("/api/near_misses", headers=worker).status_code == 403
    r = client.post("/api/near_misses/NM-0231/approve", headers=officer)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert r.json()["reviewed_by"].startswith("Lakshmi")
    assert client.post("/api/near_misses/NM-0231/approve", headers=officer).status_code == 409
    assert "Oil leak" in build_system_prompt(store.list("near_misses", "approved"))
    assert client.get("/").status_code == 200 and client.get("/officer").status_code == 200


def test_sign_in_rules():
    client = TestClient(app)
    assert client.post("/api/login", json={"user_id": "W-101", "pin": "0000"}).status_code == 401
    assert all("pin" not in u for u in client.get("/api/users").json())
    import pytest
    from starlette.websockets import WebSocketDisconnect
    for t in ("", "forged.token"):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(f"/ws/live?token={t}") as ws:
                ws.receive_text()
    officer = client.post("/api/login", json={"user_id": "O-001", "pin": "9999"}).json()["token"]
    with pytest.raises(WebSocketDisconnect):      # the officer can't open a worker voice session
        with client.websocket_connect(f"/ws/live?token={officer}") as ws:
            ws.receive_text()
