import asyncio

import httpx

from common.mcp import Caller
from mcp_servers import backend
from mcp_servers.appointment_mcp.server import server

PAT = Caller(sub="U-p", role="patient", patient_id="P-000001", token="tok-pat")
seen = []


def handler(req: httpx.Request) -> httpx.Response:
    seen.append(req)
    p = req.url.path
    if p == "/v1/departments":
        return httpx.Response(200, json={"items": [{"department_id": "DEP-0002", "code": "DERM"}]})
    if p == "/v1/appointments/slots":
        return httpx.Response(200, json={"items": [{"slot_id": "SL-1"}], "total": 1})
    if p == "/v1/appointments" and req.method == "POST":
        return httpx.Response(201, json={"appointment_id": "A-1", "status": "booked", "channel": "agent"})
    if p == "/v1/appointments" and req.method == "GET":
        return httpx.Response(200, json={"items": [{"appointment_id": "A-1", "slot_start": "2999-01-01T04:00:00Z"},
                                                     {"appointment_id": "A-0", "slot_start": "2001-01-01T04:00:00Z"}]})
    if p.endswith("/cancel"):
        return httpx.Response(200, json={"appointment_id": "A-1", "status": "cancelled",
                                         "waitlist_offer": {"waiting_id": "WL-1", "patient_id": "P-other"}})
    return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "nope", "details": None}})


def call(tool, args, agent="concierge", caller=PAT):
    return asyncio.run(server.call(tool, args, agent=agent, caller=caller, correlation_id="c-1"))


def test_appointment_mcp():
    backend.set_transport(httpx.MockTransport(handler))
    r = call("search_slots", {"department": "DERM", "date": "2999-01-01"})
    assert r["ok"] and r["data"]["total"] == 1 and "department_id=DEP-0002" in str(seen[-1].url)
    assert call("search_slots", {"date": "2999-01-01"})["error"]["code"] == "VALIDATION_ERROR"
    n = len(seen)
    r = call("book_appointment", {"patient_id": "P-000001", "slot_id": "SL-1", "confirmed": False})
    assert r["error"]["code"] == "GUARDRAIL_BLOCKED" and r["error"]["details"]["rule"] == "missing_confirmation"
    assert len(seen) == n
    r = call("book_appointment", {"patient_id": "P-000099", "slot_id": "SL-1", "confirmed": True})
    assert r["error"]["details"]["reason"] == "forbidden_scope" and len(seen) == n
    r = call("book_appointment", {"patient_id": "P-000001", "slot_id": "SL-1", "confirmed": True})
    req = seen[-1]
    assert r["ok"] and req.headers["authorization"] == "Bearer tok-pat" and req.headers["x-via-agent"] == "concierge"
    assert req.headers["idempotency-key"]
    assert call("book_appointment", {"patient_id": "P-000001", "slot_id": "SL-1", "confirmed": True},
                agent="triage")["error"]["details"]["reason"] == "tool_not_allowed"
    r = call("cancel", {"patient_id": "P-000001", "appointment_id": "A-1", "confirmed": True})
    assert r["data"]["waitlist_offer_made"] is True and "waitlist_offer" not in r["data"]["appointment"]
    r = call("list_appointments", {"patient_id": "P-000001"})
    assert [a["appointment_id"] for a in r["data"]["items"]] == ["A-1"]
