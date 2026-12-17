"""Agent -> LocalToolClient -> lab-mcp -> (MockTransport) REST: checks the tool data shapes line up."""
import asyncio

import httpx

from agents.base import FakeLLM
from agents.lab_results import LabResultsAgent
from common.mcp import Caller, LocalToolClient
from mcp_servers import backend
from mcp_servers.lab_mcp.server import server

K = {"test_code": "K", "name": "Potassium", "value": 6.8, "unit": "mmol/L", "ref_low": 3.5, "ref_high": 5.1,
     "critical_low": 2.5, "critical_high": 6.5, "flag": "critical_high", "abnormal": True}
posts = []


def handler(req):
    p = req.url.path
    if p.endswith("/results"):
        return httpx.Response(200, json={"order_id": "LO-1", "patient_id": "P-1", "results": [K]})
    if "reference-ranges" in p:
        return httpx.Response(200, json=K)
    if p.endswith("/explanation-draft"):
        posts.append(req.url.path)
        return httpx.Response(201, json={"order_id": "LO-1", "status": "draft", "ai_generated": True, "created_at": "t"})
    if p == "/v1/lab/critical-alerts":
        return httpx.Response(200, json={"items": [{"alert_id": "CA-1", "order_id": "LO-1", "doctor_id": "D-1", "status": "sent"}]})
    if p == "/v1/notifications":
        posts.append(req.headers["idempotency-key"])
        return httpx.Response(201, json={"notification_id": "NTF-1", "status": "delivered"})
    return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "x"}})


async def no_kb(query, k, flt, agent=None):
    from rag.retrieve import RagResult
    return RagResult()


def test_critical_alert_end_to_end_over_mcp():
    backend.set_transport(httpx.MockTransport(handler))
    llm = FakeLLM({"ExplanationStatements": {"statements": [
        {"text": "Your potassium is 6.8 mmol/L, higher than the usual range.", "source_refs": [{"type": "result", "id": "LO-1:K"}]}]}})
    a = LabResultsAgent(llm=llm, tools=LocalToolClient({"lab": server}), retrieve_fn=no_kb)
    svc = Caller(sub="orchestrator", role="service", scopes=["notify:send", "lab:results:read", "lab:ref:read", "lab:draft:write"], token="t")
    r = asyncio.run(a.run("critical_alert", {"alert_id": "CA-1", "order_id": "LO-1"}, caller=svc, trigger="event"))
    assert r.status == "COMPLETED", (r.error, r.block)
    assert r.result["notified"] and r.result["review"]["explanation_status"] == "EXPLANATION_DRAFTED"
    assert posts[0] == "critical-CA-1" and posts[1].endswith("/explanation-draft")
