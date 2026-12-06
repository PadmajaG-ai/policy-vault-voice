"""Adapter to the plant's EHS / permit system of record.

The agent never talks to the EHS system directly: it calls our tools, and the tools call
this adapter. Swapping systems (ServiceNow today, SAP EHS Incident Management tomorrow)
means writing one more class here, nothing else changes.

EHS=local      -> records stay in our own store (default)
EHS=servicenow -> also creates records in a ServiceNow instance through its Table API.
                  Needs SN_INSTANCE (e.g. dev12345), SN_USER, SN_PASSWORD.
"""
import asyncio
import logging
import os

import httpx

log = logging.getLogger("ehs")


class LocalEhs:
    name = "local"

    async def submit(self, kind: str, doc: dict) -> str | None:
        return None   # nothing external; our store is the record


class ServiceNowEhs:
    name = "servicenow"

    def __init__(self):
        self.base = f"https://{os.environ['SN_INSTANCE']}.service-now.com/api/now/table/"
        self.auth = (os.environ["SN_USER"], os.environ["SN_PASSWORD"])
        self.table = os.getenv("SN_TABLE", "incident")

    async def submit(self, kind: str, doc: dict) -> str | None:
        if kind == "permits":
            short = f"[Permit request] {doc['job']} on {doc['asset_id']}, {doc['start_time']}"
            desc = (f"Standby: {doc.get('standby_person') or '-'}\nRequested by voice by "
                    f"{doc.get('raised_by_name', '?')} ({doc.get('raised_by', '?')}). Policy Vault Voice {doc['id']}.")
        else:
            short = f"[Near miss] {doc['what'][:120]}"
            desc = (f"Where: {doc['where']}\nInjury: {doc['injury']}\nImmediate action: {doc['immediate_action']}\n"
                    f"Reported by voice in {doc.get('language', '?')}; approved by safety officer. {doc['id']}.")
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(self.base + self.table, auth=self.auth,
                                  json={"short_description": short, "description": desc, "category": "safety"},
                                  headers={"Accept": "application/json"})
            r.raise_for_status()
            return r.json()["result"]["number"]


def make_ehs():
    return ServiceNowEhs() if os.getenv("EHS", "local") == "servicenow" else LocalEhs()


async def submit_safely(ehs, kind: str, doc: dict) -> dict:
    """Send to the EHS system without ever losing the record: if the EHS system is down, our own store
    still has it, marked so it can be re-sent."""
    try:
        ref = await ehs.submit(kind, doc)
        return {"ehs_ref": ref, "ehs_system": ehs.name} if ref else {}
    except Exception as ex:
        log.warning("EHS submit failed for %s: %s", doc.get("id"), ex)
        return {"ehs_error": f"{type(ex).__name__}: {str(ex)[:120]}", "ehs_system": ehs.name}


if __name__ == "__main__":
    # Connection check:  python -m app.ehs   (uses EHS/SN_* from .env)
    from dotenv import load_dotenv
    load_dotenv()
    ehs = make_ehs()
    test = {"id": "TEST-0001", "job": "connection test", "asset_id": "TANK-3", "start_time": "now",
            "standby_person": "-", "raised_by_name": "Policy Vault Voice", "raised_by": "SYSTEM"}
    print(f"EHS={ehs.name}:", asyncio.run(submit_safely(ehs, "permits", test)) or "local mode, nothing sent")
