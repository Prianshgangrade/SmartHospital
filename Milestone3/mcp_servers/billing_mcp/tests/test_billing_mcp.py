import asyncio

import httpx

from common.http import ServiceClient
from common.mcp import Caller
from mcp_servers.billing_mcp import tools
from mcp_servers.billing_mcp.server import server

seen = []


def handler(req: httpx.Request):
    seen.append(req)
    p = req.url.path
    if p == "/v1/invoices/INV-1":
        return httpx.Response(200, json={"invoice_id": "INV-1", "lines": [], "total": "100.00"})
    if p == "/v1/charges":
        return httpx.Response(200, json={"items": [{"charge_id": "CH-1"}], "total": 1})
    if p == "/v1/claims/precheck":
        return httpx.Response(200, json={"precheck_id": "PC-1", "invoice_id": "INV-1", "result": "ready", "findings": []})
    return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "nope", "details": None}})


def run(coro):
    return asyncio.run(coro)


def test_billing_tools():
    tools.set_client(ServiceClient("http://bl", transport=httpx.MockTransport(handler), retries=0))
    bo = Caller(sub="U-5", role="billing_officer", token="tok-bo")
    ag = "billing_insurance"
    r = run(server.call("get_invoice", {"invoice_id": "INV-1"}, agent=ag, caller=bo))
    assert r["ok"] and r["data"]["total"] == "100.00" and seen[-1].headers["authorization"] == "Bearer tok-bo"
    assert seen[-1].headers["x-via-agent"] == ag
    r = run(server.call("get_charges", {"invoice_id": "INV-1"}, agent=ag, caller=bo))
    assert r["data"] == {"items": [{"charge_id": "CH-1"}], "total": 1}
    assert run(server.call("get_charges", {}, agent=ag, caller=bo))["error"]["code"] == "VALIDATION_ERROR"
    r = run(server.call("precheck_claim", {"invoice_id": "INV-1"}, agent=ag, caller=bo))
    assert r["ok"] and r["data"]["precheck_id"] == "PC-1" and seen[-1].method == "POST" and "idempotency-key" in seen[-1].headers
    assert run(server.call("get_invoice", {"invoice_id": "X"}, agent=ag, caller=bo))["error"]["code"] == "NOT_FOUND"
    n = len(seen)
    assert run(server.call("get_invoice", {"invoice_id": "INV-1"}, agent="pharmacy_safety", caller=bo))["error"]["details"]["reason"] == "tool_not_allowed"
    assert run(server.call("get_invoice", {"invoice_id": "INV-1"}, agent=ag, caller=Caller(sub="d", role="doctor")))["error"]["details"]["reason"] == "forbidden_role"
    assert len(seen) == n
    # no tool can submit a claim
    assert "submit_claim" not in server.registry
    tools.set_client(None)
