import asyncio

import httpx

from common.http import ServiceClient
from common.mcp import Caller
from mcp_servers.pharmacy_mcp import tools
from mcp_servers.pharmacy_mcp.server import server

seen = []


def handler(req: httpx.Request):
    seen.append(req)
    if req.url.path.endswith("/prescriptions/RX-1"):
        return httpx.Response(200, json={"prescription_id": "RX-1", "patient_id": "P-1", "items": [], "warnings": [
            {"type": "STOCK", "severity": "MODERATE", "drug_id": "D1", "other_drug_id": None, "code": "X", "source_id": None}]})
    if req.url.path == "/v1/stock/D1":
        return httpx.Response(200, json={"drug_id": "D1", "on_hand": 2, "requested": 5, "sufficient": False})
    return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "nope", "details": None}})


def run(coro):
    return asyncio.run(coro)


def test_pharmacy_tools():
    tools.set_client(ServiceClient("http://ph", transport=httpx.MockTransport(handler), retries=0))
    ph = Caller(sub="U-9", role="pharmacist", token="tok-ph")
    r = run(server.call("get_prescription", {"prescription_id": "RX-1"}, agent="pharmacy_safety", caller=ph))
    assert r["ok"] and r["data"]["warnings"][0]["type"] == "STOCK" and r["meta"]["endpoint_id"] == "ph2"
    assert seen[-1].headers["authorization"] == "Bearer tok-ph" and seen[-1].headers["x-via-agent"] == "pharmacy_safety"
    r = run(server.call("check_stock", {"drug_id": "D1", "quantity": 5}, agent="pharmacy_safety", caller=ph))
    assert r["data"]["sufficient"] is False and seen[-1].url.params["quantity"] == "5"
    r = run(server.call("get_prescription", {"prescription_id": "NOPE"}, agent="pharmacy_safety", caller=ph))
    assert r["error"]["code"] == "NOT_FOUND" and r["error"]["status"] == 404
    n = len(seen)
    r = run(server.call("get_prescription", {"prescription_id": "RX-1"}, agent="billing_insurance", caller=ph))
    assert r["error"]["details"]["reason"] == "tool_not_allowed" and len(seen) == n
    r = run(server.call("get_prescription", {"prescription_id": "RX-1"}, agent="pharmacy_safety",
                        caller=Caller(sub="U-1", role="patient", patient_id="P-1")))
    assert r["error"]["details"]["reason"] == "forbidden_role" and len(seen) == n
    svc = Caller(sub="svc:o", role="service", scopes=["pharmacy:rx:read"])
    assert run(server.call("get_prescription", {"prescription_id": "RX-1"}, agent="pharmacy_safety", caller=svc))["ok"]
    assert run(server.call("check_stock", {"drug_id": "D1"}, agent="pharmacy_safety", caller=svc))["error"]["details"]["reason"] == "forbidden_scope"
    tools.set_client(None)
