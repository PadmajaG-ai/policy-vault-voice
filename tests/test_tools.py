import asyncio

from app.store import LocalStore
from app.ehs import LocalEhs
from app.tools import Toolbox, find_sop


def run(c):
    return asyncio.run(c)


def box(tmp_path):
    return Toolbox(LocalStore(str(tmp_path / "db.json")), LocalEhs())


def test_find_sop():
    assert find_sop("TANK-3", "tank cleaning")["id"] == "SOP-07"
    assert find_sop("LINE-2-PRESS", "die change")["id"] == "SOP-15"
    assert find_sop("BOILER-2", "welding")["id"] == "SOP-21"
    assert find_sop("TANK-3", "crane lifting") is None


def test_permit_rules(tmp_path):
    t = box(tmp_path)
    r, _ = run(t.propose_permit("TANK-9", "tank cleaning", "2 pm"))
    assert "Unknown asset" in r["error"]
    r, _ = run(t.propose_permit("TANK-3", "tank cleaning", "2 pm"))
    assert "standby" in r["error"]
    r, _ = run(t.propose_permit("TANK-3", "crane lifting", "2 pm", "Ravi"))
    assert "No approved SOP" in r["error"]
    r, ev = run(t.propose_permit("tank 3", "tank cleaning", "today 2 pm", "Ravi"))
    assert r["draft_id"] == "D1" and ev[0]["doc"]["sop"] == "SOP-07"


def test_confirm_needs_new_turn(tmp_path):
    t = box(tmp_path)
    t.turn = 1
    r, _ = run(t.propose_permit("TANK-3", "tank cleaning", "2 pm", "Ravi"))
    r2, _ = run(t.confirm_action(r["draft_id"]))
    assert "not confirmed" in r2["error"]
    t.turn = 2
    r3, ev = run(t.confirm_action(r["draft_id"]))
    assert r3["id"] == "PR-1001" and ev[0]["status"] == "sent_to_supervisor"
    assert t.store.list("permits")[0]["standby_person"] == "Ravi"


def test_near_miss_pending(tmp_path):
    t = box(tmp_path)
    r, _ = run(t.propose_near_miss("Ladder slipped", "Line 2", "None", "Area cleaned", "Tamil"))
    t.turn = 1
    r2, _ = run(t.confirm_action(r["draft_id"]))
    assert r2["id"] == "NM-0231"
    assert t.store.get("near_misses", "NM-0231")["status"] == "pending_review"


def test_gas_in_code(tmp_path):
    t = box(tmp_path)
    ok, _ = run(t.check_gas(20.9, 2, 3))
    bad, ev = run(t.check_gas(18.0, 12, 3))
    assert ok["safe_to_enter"] and not bad["safe_to_enter"] and len(bad["failed"]) == 2
    assert ev[0]["status"] == "fail"


def test_ehs_down_keeps_record(tmp_path):
    class Down:
        name = "servicenow"

        async def submit(self, kind, doc):
            raise ConnectionError("instance asleep")
    t = Toolbox(LocalStore(str(tmp_path / "db.json")), Down())
    r, _ = run(t.propose_permit("TANK-3", "tank cleaning", "2 pm", "Ravi"))
    t.turn = 1
    r2, _ = run(t.confirm_action(r["draft_id"]))
    saved = t.store.get("permits", r2["id"])
    assert saved["status"] == "sent_to_supervisor" and "instance asleep" in saved["ehs_error"]


def test_servicenow_payload(monkeypatch):
    import httpx
    from app.ehs import ServiceNowEhs, submit_safely
    monkeypatch.setenv("SN_INSTANCE", "dev1"); monkeypatch.setenv("SN_USER", "u"); monkeypatch.setenv("SN_PASSWORD", "p")
    seen = {}

    def handler(request):
        seen["url"], seen["body"] = str(request.url), request.content.decode()
        return httpx.Response(201, json={"result": {"number": "INC0010001"}})
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    out = run(submit_safely(ServiceNowEhs(), "near_misses", {"id": "NM-0231", "what": "Ladder slipped", "where": "Line 2",
                                                             "injury": "None", "immediate_action": "Wiped", "language": "Tamil"}))
    assert out == {"ehs_ref": "INC0010001", "ehs_system": "servicenow"}
    assert seen["url"] == "https://dev1.service-now.com/api/now/table/incident" and "Ladder slipped" in seen["body"]
