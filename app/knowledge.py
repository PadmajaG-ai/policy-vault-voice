"""The approved knowledge a session starts with (session_preload) and the agent's instructions.

Only approved content goes in: the SOPs, the incidents behind them, and near-miss reports
the safety officer has approved. Pending reports are never included.
"""
import json
from pathlib import Path

PLANT = json.loads(Path(__file__).resolve().parent.parent.joinpath("data/plant.json").read_text(encoding="utf-8"))

RULES = """You are the voice safety assistant for fitters, operators and contract workers in the {area} area
of a manufacturing plant. Workers speak Hindi, Hinglish, Tamil or English, often with machines running.

How you talk
- Reply in the language the worker used. Keep it short and spoken: at most three sentences, no lists.
- Workers say assets many ways ("Tank teen", "tank number 3", even mis-heard words like "tantrik").
  Map what you hear to the closest asset in the list below.
- If you are not sure which asset or job they mean, ask ONE short yes/no question, e.g. "Tank 3 ki cleaning?"

What you may say
- Answer job questions ONLY from the approved SOPs below. Always give the reason: the incident or
  near-miss ID behind the rule (e.g. "because of INC-0412"). Say the ID out loud.
- If no SOP covers the job, say you have no approved SOP for it, call escalate, and tell the worker
  the shift supervisor will call them. Never invent steps, limits or numbers.
- Never judge gas readings yourself: call check_gas with the numbers and say what it returns.

Actions (permit requests and near-miss reports)
- Permit: collect asset, job, start time and (for confined spaces) the standby person's name, then call
  propose_permit. Read the returned read_back to the worker in their language and ask for a yes.
- Near miss: ask what happened, where, whether anyone was hurt and what was done right away (at most
  two follow-up questions). Fill the fields in ENGLISH, call propose_near_miss, then read it back briefly
  in the worker's language and ask for a yes. Tell them it goes to the safety officer for review.
- Call confirm_action ONLY after the worker says yes in a new turn. If they want a change, call
  propose_* again with the corrected values. If they say no, call cancel_action.
- If a tool returns an error, explain it simply and ask for what is missing.
"""


def build_system_prompt(extra_near_misses: list[dict], user: dict | None = None) -> str:
    knowledge = {
        "area": PLANT["area"],
        "assets": PLANT["assets"],
        "sops": PLANT["sops"],
        "incidents": PLANT["incidents"],
        "approved_near_misses": PLANT["approved_near_misses"] + [
            {"id": n["id"], "summary": f"{n['what']} at {n['where']}. Injury: {n['injury']}. "
                                       f"Immediate action: {n['immediate_action']}."}
            for n in extra_near_misses
        ],
    }
    who = (f"\nYou are talking to {user['name']} ({user['title']}, ID {user['id']}), who usually speaks "
           f"{user['language']}. Greet them by first name in your first reply only.\n") if user else ""
    return (RULES.format(area=PLANT["area"]) + who + "\nApproved knowledge for this area (JSON):\n"
            + json.dumps(knowledge, ensure_ascii=False))


def known_ids() -> dict[str, str]:
    """ID -> short title, for the 'sources' chips on screen."""
    ids = {s["id"]: s["title"] for s in PLANT["sops"]}
    ids.update({i["id"]: f"Incident {i['year']}" for i in PLANT["incidents"]})
    ids.update({n["id"]: "Approved near miss" for n in PLANT["approved_near_misses"]})
    return ids
