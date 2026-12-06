"""Where permits, near-miss reports and escalations are kept.

STORE=local     -> a JSON file (default, for running on your laptop)
STORE=firestore -> Firestore in your Google Cloud project (use this on Cloud Run, so the
                   worker screen and the officer screen see the same data)
"""
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

PREFIX = {"permits": "PR", "near_misses": "NM", "escalations": "ESC"}
START = {"permits": 1001, "near_misses": 231, "escalations": 1}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class LocalStore:
    def __init__(self, path: str = "data/runtime.json"):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.db = json.loads(self.path.read_text()) if self.path.exists() else {k: {} for k in PREFIX}

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.db, indent=2, ensure_ascii=False))

    def add(self, kind: str, doc: dict) -> dict:
        with self.lock:
            n = START[kind] + len(self.db[kind])
            doc = {**doc, "id": f"{PREFIX[kind]}-{n:04d}", "created": now_iso()}
            self.db[kind][doc["id"]] = doc
            self._save()
            return doc

    def update(self, kind: str, doc_id: str, fields: dict) -> dict | None:
        with self.lock:
            if doc_id not in self.db[kind]:
                return None
            self.db[kind][doc_id].update(fields)
            self._save()
            return self.db[kind][doc_id]

    def get(self, kind: str, doc_id: str) -> dict | None:
        return self.db[kind].get(doc_id)

    def list(self, kind: str, status: str | None = None) -> list[dict]:
        docs = sorted(self.db[kind].values(), key=lambda d: d["created"], reverse=True)
        return [d for d in docs if status is None or d.get("status") == status]


class FirestoreStore:
    def __init__(self):
        from google.cloud import firestore
        self.fs = firestore
        self.db = firestore.Client()

    def add(self, kind: str, doc: dict) -> dict:
        counter = self.db.collection("counters").document(kind)

        @self.fs.transactional
        def next_id(tx):
            snap = counter.get(transaction=tx)
            n = (snap.get("n") if snap.exists else START[kind] - 1) + 1
            tx.set(counter, {"n": n})
            return n

        n = next_id(self.db.transaction())
        doc = {**doc, "id": f"{PREFIX[kind]}-{n:04d}", "created": now_iso()}
        self.db.collection(kind).document(doc["id"]).set(doc)
        return doc

    def update(self, kind: str, doc_id: str, fields: dict) -> dict | None:
        ref = self.db.collection(kind).document(doc_id)
        if not ref.get().exists:
            return None
        ref.update(fields)
        return ref.get().to_dict()

    def get(self, kind: str, doc_id: str) -> dict | None:
        snap = self.db.collection(kind).document(doc_id).get()
        return snap.to_dict() if snap.exists else None

    def list(self, kind: str, status: str | None = None) -> list[dict]:
        docs = [d.to_dict() for d in self.db.collection(kind).stream()]
        docs.sort(key=lambda d: d["created"], reverse=True)
        return [d for d in docs if status is None or d.get("status") == status]


def make_store():
    return FirestoreStore() if os.getenv("STORE", "local") == "firestore" else LocalStore()
