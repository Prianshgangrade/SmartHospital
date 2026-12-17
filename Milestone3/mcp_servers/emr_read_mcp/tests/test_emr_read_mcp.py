import asyncio

import httpx

from common.mcp import Caller
from mcp_servers import backend
from mcp_servers.emr_read_mcp.server import server

DOC = Caller(sub="U-doc", role="doctor", doctor_id="D-1", token="tok-doc")
seen = []


def handler(req: httpx.Request) -> httpx.Response:
    seen.append(req)
    p = req.url.path
    if p == "/v1/encounters/E-1":
        return httpx.Response(200, json={"encounter_id": "E-1", "allergies": [], "notes": []})
    if p == "/v1/orders":
        return httpx.Response(200, json={"items": [{"order_id": "LO-1"}], "total": 1})
    if p == "/v1/results":
        return httpx.Response(200, json={"items": [], "total": 0})
    if p.endswith("/summary-drafts"):
        return httpx.Response(201, json={"draft_id": "DRF-1", "status": "draft", "ai_generated": True})
    return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "nope", "details": None}})


def call(tool, args, agent="clinical_docs", caller=DOC):
    return asyncio.run(server.call(tool, args, agent=agent, caller=caller, correlation_id="c-1"))


def test_emr_read_mcp():
    backend.set_transport(httpx.MockTransport(handler))
    assert call("get_encounter", {"encounter_id": "E-1"})["data"]["encounter_id"] == "E-1"
    assert call("get_orders", {"encounter_id": "E-1"})["data"]["total"] == 1
    assert call("get_orders", {})["error"]["code"] == "VALIDATION_ERROR"
    assert call("get_results", {"encounter_id": "E-1"})["ok"]
    st = [{"text": "Allergy to penicillin.", "source_refs": [{"type": "allergy", "id": "AL-1"}]}]
    r = call("save_summary_draft", {"encounter_id": "E-1", "kind": "encounter_summary", "text": "- x", "statements": st})
    assert r["ok"] and r["data"]["draft_id"] == "DRF-1" and seen[-1].headers["x-via-agent"] == "clinical_docs"
    n = len(seen)
    r = call("save_summary_draft", {"encounter_id": "E-1", "kind": "encounter_summary", "text": "- x", "statements": st,
                                     "status": "APPROVED"})
    assert r["error"]["code"] == "VALIDATION_ERROR"
    r = call("save_summary_draft", {"encounter_id": "E-1", "kind": "encounter_summary", "text": "- x",
                                     "statements": [{"text": "x", "source_refs": []}]})
    assert not r["ok"]
    assert call("get_encounter", {"encounter_id": "E-1"}, agent="lab_results")["error"]["details"]["reason"] == "tool_not_allowed"
    assert len(seen) == n
