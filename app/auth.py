"""Demo sign-in with roles.

Workers sign in to talk to the agent; only the safety officer can review near-miss reports.
A signed token (HMAC) proves who the caller is on every request and on the voice WebSocket.

Production: replace with company SSO (Google Workspace through Identity-Aware Proxy, or SAP
Identity Authentication) and keep the same role checks.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

from fastapi import Header, HTTPException

USERS = {u["id"]: u for u in json.loads(
    Path(__file__).resolve().parent.parent.joinpath("data/users.json").read_text(encoding="utf-8"))["users"]}
SECRET = (os.getenv("SESSION_SECRET") or secrets.token_hex(32)).encode()
TTL_S = 12 * 3600   # one shift


def public(user: dict) -> dict:
    return {k: user[k] for k in ("id", "name", "role", "title", "language")}


def login(user_id: str, pin: str) -> str:
    u = USERS.get(user_id)
    if not u or not hmac.compare_digest(u["pin"], str(pin)):
        raise HTTPException(401, "Wrong user or PIN")
    body = base64.urlsafe_b64encode(json.dumps({"id": u["id"], "exp": int(time.time()) + TTL_S}).encode()).decode()
    sig = hmac.new(SECRET, body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify(token: str | None) -> dict | None:
    try:
        body, sig = (token or "").rsplit(".", 1)
        if not hmac.compare_digest(sig, hmac.new(SECRET, body.encode(), hashlib.sha256).hexdigest()):
            return None
        data = json.loads(base64.urlsafe_b64decode(body))
        return USERS.get(data["id"]) if data["exp"] > time.time() else None
    except Exception:
        return None


def require(role: str):
    """FastAPI dependency: the caller must be signed in with this role."""
    def dep(authorization: str | None = Header(default=None)):
        user = verify((authorization or "").removeprefix("Bearer ").strip())
        if not user:
            raise HTTPException(401, "Sign in first")
        if user["role"] != role:
            raise HTTPException(403, f"Only the {role} can do this")
        return user
    return dep
