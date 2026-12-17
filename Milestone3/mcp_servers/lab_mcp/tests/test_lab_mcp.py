import asyncio

import httpx

from common.mcp import Caller
from mcp_servers import backend
from mcp_servers.lab_mcp.server import server

DOC = Caller(sub="U-doc", role="doctor", doctor_id="D-1", token="tok-doc")
seen = []


def handler(req: httpx.Request) -> httpx.Response:
    seen.append(req)
    p = req.url.path
    if p.endswith("/results") and req.method == "GET":
        return httpx.Response(200, json={"order_id": "LO-1", "results": [{"test_code": "K", "value": 6.8, "flag": "critical_high"}]})
    if p.endswith("/explanation-draft"):
        return httpx.Response(201, json={"order_id": "LO-1", "status": "draft", "ai_generated": True, "created_at": "t"})
    if p == "/v1/lab/critical-alerts":
        return httpx.Response(200, json={"items": [
            {"alert_id": "CA-1", "order_id": "LO-1", "doctor_id": "D-1", "status": "sent"},
            {"alert_id": "CA-2", "order_id": "LO-2", "doctor_id": "D-1", "status": "acknowledged"}], "total": 2})
    if p == "/v1/notifications":
        h = {"Idempotent-Replay": "true"} if len([r for r in seen if r.url.path == p]) > 1 else {}
        return httpx.Response(201, json={"notification_id": "NTF-1", "status": "delivered"}, headers=h)
    return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "nope", "details": None}})


def call(tool, args, agent="lab_results", caller=DOC):
    return asyncio.run(server.call(tool, args, agent=agent, caller=caller, correlation_id="c-1"))


def test_lab_mcp_tools_and_enforcement():
    backend.set_transport(httpx.MockTransport(handler))
    r = call("get_result", {"order_id": "LO-1"})
    assert r["ok"] and r["data"]["results"][0]["flag"] == "critical_high"
    assert seen[-1].headers["authorization"] == "Bearer tok-doc" and seen[-1].headers["x-via-agent"] == "lab_results"
    r = call("save_explanation_draft", {"order_id": "LO-1", "text": "hi", "sources": [{"title": "t", "url": "u"}]})
    assert r["ok"] and r["data"]["status"] == "EXPLANATION_DRAFTED" and "idempotency-key" in seen[-1].headers
    # notify_doctor: reads the alert, posts one notification keyed critical-<alert_id>; replay -> already_sent
    r = call("notify_doctor", {"alert_id": "CA-1"})
    assert r["ok"] and r["data"]["idempotency_key"] == "critical-CA-1" and r["data"]["already_sent"] is False
    assert seen[-1].headers["idempotency-key"] == "critical-CA-1"
    assert call("notify_doctor", {"alert_id": "CA-1"})["data"]["already_sent"] is True
    r = call("notify_doctor", {"alert_id": "CA-2"})
    assert r["error"]["code"] == "INVALID_STATE" and r["error"]["details"]["rule"] == "already_acknowledged"
    assert call("notify_doctor", {"alert_id": "CA-9"})["error"]["code"] == "NOT_FOUND"
    # enforcement: wrong agent, wrong role, service scope
    n = len(seen)
    assert call("get_result", {"order_id": "LO-1"}, agent="triage")["error"]["details"] == {"reason": "tool_not_allowed"}
    pat = Caller(sub="p", role="patient", patient_id="P-1", token="t")
    assert call("get_result", {"order_id": "LO-1"}, caller=pat)["error"]["details"] == {"reason": "forbidden_role"}
    svc = Caller(sub="s", role="service", scopes=["lab:results:read"], token="t")
    assert call("get_result", {"order_id": "LO-1"}, caller=svc)["ok"]
    assert call("save_explanation_draft", {"order_id": "LO-1", "text": "x"}, caller=svc)["error"]["details"] == {"reason": "forbidden_scope"}
    assert len(seen) == n + 1
