"""Policy Vault Voice server.

  /            worker screen (hold-to-talk)
  /officer     safety officer screen (approve near-miss reports, see permits)
  /ws/live     voice session WebSocket
  /api/...     data for the officer screen
"""
import asyncio
import logging
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from fastapi import Depends, FastAPI, HTTPException, WebSocket   # noqa: E402
from fastapi.responses import FileResponse               # noqa: E402
from pydantic import BaseModel                           # noqa: E402

from .auth import USERS, login, public, require, verify  # noqa: E402

from .ehs import make_ehs, submit_safely                 # noqa: E402
from .live import run_session                            # noqa: E402
from .store import make_store, now_iso                   # noqa: E402

logging.basicConfig(level=logging.INFO)
STATIC = Path(__file__).resolve().parent.parent / "static"

app = FastAPI(title="Policy Vault Voice")
app.state.store = make_store()
app.state.ehs = make_ehs()


@app.get("/")
def worker_page():
    return FileResponse(STATIC / "index.html")


@app.get("/officer")
def officer_page():
    return FileResponse(STATIC / "officer.html")


@app.get("/healthz")
def health():
    return {"ok": True}


class Login(BaseModel):
    user_id: str
    pin: str


@app.get("/api/users")
def users():
    """Names and roles for the sign-in screen (never the PINs)."""
    return [public(u) for u in USERS.values()]


@app.post("/api/login")
def do_login(body: Login):
    return {"token": login(body.user_id, body.pin), "user": public(USERS[body.user_id])}


@app.websocket("/ws/live")
async def live(ws: WebSocket, token: str = ""):
    user = verify(token)
    if not user or user["role"] != "worker":
        await ws.close(code=4401, reason="Sign in as a worker first")
        return
    await run_session(ws, app.state.store, app.state.ehs, user)


@app.get("/api/{kind}")
async def list_items(kind: str, status: str | None = None, officer=Depends(require("officer"))):
    if kind not in ("permits", "near_misses", "escalations"):
        raise HTTPException(404)
    return await asyncio.to_thread(app.state.store.list, kind, status)


@app.post("/api/near_misses/{nm_id}/{decision}")
async def review(nm_id: str, decision: str, officer=Depends(require("officer"))):
    """The approval gate: only the safety officer can approve, and only approved reports reach
    the knowledge base and the EHS system. A worker can never approve a report."""
    if decision not in ("approve", "reject"):
        raise HTTPException(400, "decision must be approve or reject")
    store = app.state.store
    doc = await asyncio.to_thread(store.get, "near_misses", nm_id)
    if not doc:
        raise HTTPException(404)
    if doc["status"] != "pending_review":
        raise HTTPException(409, f"already {doc['status']}")
    fields = {"status": "approved" if decision == "approve" else "rejected",
              "reviewed_by": f"{officer['name']} ({officer['id']})", "reviewed_at": now_iso()}
    if decision == "approve":
        fields |= await submit_safely(app.state.ehs, "near_misses", doc)
    return await asyncio.to_thread(store.update, "near_misses", nm_id, fields)
