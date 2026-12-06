"""The agent's tools. Gemini decides WHEN to call them; the rules live here, in code.

Rules enforced in code, whatever the model says:
- An asset must exist in the plant list.
- A permit needs an approved SOP for that job on that asset.
- Confined-space permits need a named standby person (SOP-07).
- Nothing is written until the worker confirms in a NEW spoken turn after the read-back.
- Gas readings are compared with the limits here, not by the model.
- Near-miss reports are saved as pending; they reach the knowledge base and the EHS system
  only after the safety officer approves them (see main.py).
"""
import asyncio
import re

from .ehs import submit_safely
from .knowledge import PLANT

S = {"type": "STRING"}
N = {"type": "NUMBER"}


def decl(name, description, props, required):
    return {"name": name, "description": description,
            "parameters": {"type": "OBJECT", "properties": props, "required": required}}


DECLARATIONS = [
    decl("propose_permit", "Draft a work permit request. Nothing is sent until confirm_action.",
         {"asset_id": {**S, "description": "Asset ID from the asset list, e.g. TANK-3"},
          "job": {**S, "description": "The specific job in English, e.g. 'tank cleaning'"},
          "start_time": {**S, "description": "When the work starts, e.g. 'today 2 pm'"},
          "standby_person": {**S, "description": "Name of the standby person (required for tanks)"}},
         ["asset_id", "job", "start_time"]),
    decl("propose_near_miss", "Draft a near-miss report in English. Nothing is saved until confirm_action.",
         {"what": {**S, "description": "What happened, in English, one or two sentences"},
          "where": {**S, "description": "Location or asset"},
          "injury": {**S, "description": "Injury, or 'None'"},
          "immediate_action": {**S, "description": "What was done right away"},
          "language": {**S, "description": "Language the worker spoke, e.g. Tamil"}},
         ["what", "where", "injury", "immediate_action", "language"]),
    decl("confirm_action", "Submit a drafted permit or report after the worker said yes in a new turn.",
         {"draft_id": S}, ["draft_id"]),
    decl("cancel_action", "Drop a draft the worker rejected.", {"draft_id": S}, ["draft_id"]),
    decl("check_gas", "Compare gas test readings with the plant limits.",
         {"o2_percent": N, "h2s_ppm": N, "lel_percent": N}, ["o2_percent", "h2s_ppm", "lel_percent"]),
    decl("escalate", "Connect the worker to the shift supervisor when no SOP covers the question.",
         {"question": {**S, "description": "The worker's question in English"},
          "reason": {**S, "description": "Why you are escalating"}},
         ["question", "reason"]),
]


def find_sop(asset_id: str, job: str) -> dict | None:
    words = set(re.findall(r"[a-z]+", job.lower()))
    for sop in PLANT["sops"]:
        if asset_id not in sop["applies_to"]:
            continue
        for j in sop["jobs"] + [sop["title"].lower()]:
            if words & set(j.split()) - {"work", "and", "for", "the"}:
                return sop
    return None


class Toolbox:
    """One per voice session."""

    def __init__(self, store, ehs, user: dict | None = None):
        self.store, self.ehs = store, ehs
        self.who = {"raised_by": user["id"], "raised_by_name": user["name"]} if user else {}
        self.turn = 0              # increases each time the worker presses the talk button
        self.drafts: dict[str, dict] = {}

    async def call(self, name: str, args: dict) -> tuple[dict, list[dict]]:
        """Run a tool. Returns (result for Gemini, events for the screen)."""
        fn = getattr(self, name, None)
        if name not in {d["name"] for d in DECLARATIONS} or fn is None:
            return {"error": f"unknown tool {name}"}, []
        try:
            return await fn(**args)
        except TypeError as ex:
            return {"error": f"bad arguments: {ex}"}, []

    def _draft(self, kind, doc, read_back):
        draft_id = f"D{len(self.drafts) + 1}"
        self.drafts[draft_id] = {"kind": kind, "doc": doc, "turn": self.turn}
        result = {"draft_id": draft_id, "read_back": read_back,
                  "next": "Read this back in the worker's language and ask for a yes. "
                          "Call confirm_action only after they say yes in a new turn."}
        event = {"type": "draft", "draft_id": draft_id, "kind": kind, "doc": doc, "read_back": read_back}
        return result, [event]

    async def propose_permit(self, asset_id, job, start_time, standby_person=None):
        asset_id = asset_id.upper().replace(" ", "-")
        if asset_id not in PLANT["assets"]:
            return {"error": f"Unknown asset '{asset_id}'. Known assets: {', '.join(PLANT['assets'])}"}, []
        sop = find_sop(asset_id, job)
        if not sop:
            return {"error": f"No approved SOP for '{job}' on {asset_id}. Do not raise a permit; escalate."}, []
        if sop["id"] == "SOP-07" and not (standby_person or "").strip():
            return {"error": "A confined-space permit needs the standby person's name (SOP-07, because of INC-0412). Ask for it."}, []
        doc = {"asset_id": asset_id, "job": job, "start_time": start_time,
               "standby_person": standby_person or None, "sop": sop["id"]}
        rb = (f"Permit request for {job} on {asset_id}, {start_time}"
              + (f", standby {standby_person}" if standby_person else "") + f". Follows {sop['id']}.")
        return self._draft("permits", doc, rb)

    async def propose_near_miss(self, what, where, injury, immediate_action, language):
        doc = {"what": what, "where": where, "injury": injury,
               "immediate_action": immediate_action, "language": language}
        if not all(str(v).strip() for v in doc.values()):
            return {"error": "Some fields are empty. Ask the worker for the missing details."}, []
        rb = f"{what} At {where}. Injury: {injury}. Action taken: {immediate_action}."
        return self._draft("near_misses", doc, rb)

    async def confirm_action(self, draft_id):
        d = self.drafts.get(draft_id)
        if not d:
            return {"error": f"No draft {draft_id}."}, []
        if self.turn <= d["turn"]:
            return {"error": "The worker has not confirmed yet. Read it back and wait for their yes."}, []
        if d["kind"] == "permits":
            doc = await asyncio.to_thread(self.store.add, "permits", {**d["doc"], **self.who, "status": "sent_to_supervisor"})
            ehs_fields = await submit_safely(self.ehs, "permits", doc)
            if ehs_fields:
                doc = await asyncio.to_thread(self.store.update, "permits", doc["id"], ehs_fields)
            msg = f"Permit request {doc['id']} sent to the shift supervisor."
        else:
            doc = await asyncio.to_thread(self.store.add, "near_misses", {**d["doc"], **self.who, "status": "pending_review"})
            msg = f"Near-miss report {doc['id']} saved and sent to the safety officer for review."
        del self.drafts[draft_id]
        return {"ok": True, "id": doc["id"], "message": msg}, [
            {"type": "action", "kind": d["kind"], "status": doc["status"], "id": doc["id"], "draft_id": draft_id,
             "detail": msg, "ehs_ref": doc.get("ehs_ref")}]

    async def cancel_action(self, draft_id):
        self.drafts.pop(draft_id, None)
        return {"ok": True}, [{"type": "action", "kind": "draft", "status": "cancelled", "draft_id": draft_id,
                               "detail": f"Draft {draft_id} cancelled"}]

    async def check_gas(self, o2_percent, h2s_ppm, lel_percent):
        lim = PLANT["gas_limits"]
        fails = []
        if not lim["o2_percent"]["min"] <= o2_percent <= lim["o2_percent"]["max"]:
            fails.append(f"O2 {o2_percent}% outside {lim['o2_percent']['min']}-{lim['o2_percent']['max']}%")
        if h2s_ppm >= lim["h2s_ppm"]["max"]:
            fails.append(f"H2S {h2s_ppm} ppm not below {lim['h2s_ppm']['max']} ppm")
        if lel_percent >= lim["lel_percent"]["max"]:
            fails.append(f"LEL {lel_percent}% not below {lim['lel_percent']['max']}%")
        result = {"safe_to_enter": not fails, "failed": fails,
                  "say": "Readings within limits; entry allowed with standby and harness." if not fails
                  else "DO NOT ENTER. Ventilate and re-test. Tell the supervisor."}
        return result, [{"type": "action", "kind": "gas_check", "status": "pass" if not fails else "fail",
                         "detail": "Gas test within limits" if not fails else "; ".join(fails)}]

    async def escalate(self, question, reason):
        doc = await asyncio.to_thread(self.store.add, "escalations",
                                      {"question": question, "reason": reason, **self.who, "status": "open"})
        return {"ok": True, "message": "Shift supervisor notified; they will call the worker."}, [
            {"type": "action", "kind": "escalation", "status": "open", "id": doc["id"],
             "detail": f"Supervisor notified: {question}"}]
