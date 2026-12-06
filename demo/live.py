"""One voice session: browser <-> this server <-> Gemini Live.

Browser -> server:  binary = 16 kHz 16-bit mono PCM from the mic (only while the button is held)
                    JSON   = {"type": "start"} (button pressed) / {"type": "stop"} (released)
Server -> browser:  binary = 24 kHz 16-bit mono PCM to play
                    JSON   = events for the screen (heard, said, sources, draft, action, latency, ...)
"""
import asyncio
import json
import logging
import os
import re
import time

from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from .knowledge import PLANT, build_system_prompt, known_ids
from .tools import DECLARATIONS, Toolbox

log = logging.getLogger("live")
MODEL = os.getenv("LIVE_MODEL", "gemini-3.8-live")
MAX_SESSION_S = int(os.getenv("MAX_SESSION_SECONDS", "300"))   # cost guard for a public demo link
# An incident cited aloud also shows the SOP it shaped, e.g. INC-0412 -> SOP-07.
SOP_FOR = {why: sop["id"] for sop in PLANT["sops"] for why in sop["why"]}
ID_RE = re.compile(r"\b(SOP|INC|NM)[\s-]?(\d{2,4})\b", re.I)

_client = None


def live_connect(config):
    """Open a Gemini Live session. Tests replace this with a fake."""
    global _client
    if _client is None:
        vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").lower() in ("1", "true")
        _client = genai.Client(http_options={"api_version": "v1beta1" if vertex else "v1beta"})
    return _client.aio.live.connect(model=MODEL, config=config)


def session_config(system_prompt: str) -> dict:
    return {
        "response_modalities": ["AUDIO"],
        "system_instruction": system_prompt,
        "tools": [{"function_declarations": DECLARATIONS}],
        "input_audio_transcription": {},
        "output_audio_transcription": {},
        # Hold-to-talk: the button marks start and end, so a pause mid-sentence never ends the turn.
        "realtime_input_config": {"automatic_activity_detection": {"disabled": True}},
    }


async def run_session(ws: WebSocket, store, ehs, user: dict, connect=None):
    connect = connect or live_connect
    await ws.accept()
    approved = await asyncio.to_thread(store.list, "near_misses", "approved")
    tools = Toolbox(store, ehs, user)
    ids = known_ids() | {n["id"]: "Approved near miss" for n in approved}
    state = {"t_release": None, "first_audio": False, "said": "", "sources": set()}

    async def send(event: dict):
        await ws.send_text(json.dumps(event, ensure_ascii=False))

    try:
        async with connect(session_config(build_system_prompt(approved, user))) as session:
            await send({"type": "ready", "model": MODEL, "user": user["name"], "max_seconds": MAX_SESSION_S,
                        "knowledge": sorted(ids)})

            async def from_browser():
                while True:
                    msg = await ws.receive()
                    if msg.get("type") == "websocket.disconnect":
                        return
                    if msg.get("bytes"):
                        await session.send_realtime_input(
                            audio=types.Blob(data=msg["bytes"], mime_type="audio/pcm;rate=16000"))
                    elif msg.get("text"):
                        cmd = json.loads(msg["text"]).get("type")
                        if cmd == "start":
                            tools.turn += 1
                            await session.send_realtime_input(activity_start=types.ActivityStart())
                        elif cmd == "stop":
                            state.update(t_release=time.perf_counter(), first_audio=False)
                            await session.send_realtime_input(activity_end=types.ActivityEnd())

            async def from_gemini():
                while True:
                    async for msg in session.receive():
                        if msg.tool_call:
                            await send({"type": "tool_start", "names": [fc.name for fc in msg.tool_call.function_calls]})
                            responses = []
                            for fc in msg.tool_call.function_calls:
                                result, events = await tools.call(fc.name, dict(fc.args or {}))
                                await send({"type": "tool", "name": fc.name, "args": dict(fc.args or {}),
                                            "ok": "error" not in result})
                                for e in events:
                                    await send(e)
                                responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=result))
                            await session.send_tool_response(function_responses=responses)
                        sc = msg.server_content
                        if not sc:
                            continue
                        if sc.interrupted:
                            await send({"type": "interrupted"})
                        if sc.input_transcription and sc.input_transcription.text:
                            await send({"type": "heard", "text": sc.input_transcription.text})
                        if sc.output_transcription and sc.output_transcription.text:
                            state["said"] += sc.output_transcription.text
                            await send({"type": "said", "text": sc.output_transcription.text})
                            found = {f"{a.upper()}-{b}" for a, b in ID_RE.findall(state["said"])}
                            found |= {SOP_FOR[i] for i in found if i in SOP_FOR}
                            new = {i for i in found if i in ids} - state["sources"]
                            if new:
                                state["sources"] |= new
                                await send({"type": "sources", "ids": [{"id": i, "title": ids[i]} for i in sorted(new)]})
                        if sc.model_turn:
                            for part in sc.model_turn.parts:
                                if part.inline_data and part.inline_data.data:
                                    if not state["first_audio"] and state["t_release"]:
                                        state["first_audio"] = True
                                        ms = round((time.perf_counter() - state["t_release"]) * 1000)
                                        await send({"type": "latency", "server_ms": ms})
                                    await ws.send_bytes(part.inline_data.data)
                        if sc.turn_complete:
                            state.update(said="", sources=set())
                            await send({"type": "turn_done"})

            tasks = [asyncio.create_task(from_browser()), asyncio.create_task(from_gemini())]
            done, pending = await asyncio.wait(tasks, timeout=MAX_SESSION_S, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                if t.exception() and not isinstance(t.exception(), WebSocketDisconnect):
                    raise t.exception()
            if not done:
                await send({"type": "error", "message": f"Session limit of {MAX_SESSION_S // 60} minutes reached. Start again."})
    except WebSocketDisconnect:
        pass
    except Exception as ex:   # show the reason on screen instead of a silent drop
        log.exception("session failed")
        try:
            await send({"type": "error", "message": f"{type(ex).__name__}: {ex}"[:300]})
        except Exception:
            pass
    finally:
        try:
            await ws.close()
        except Exception:
            pass
