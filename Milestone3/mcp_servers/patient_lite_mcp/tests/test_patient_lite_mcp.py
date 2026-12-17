import asyncio

import httpx

from common.mcp import Caller
from mcp_servers import backend
from mcp_servers.patient_lite_mcp.server import server

PAT = Caller(sub="U-p", role="patient", patient_id="P-000001", token="tok-pat")


def handler(req: httpx.Request) -> httpx.Response:
    if req.url.path == "/v1/patients/P-000001/contact":
        return httpx.Response(200, json={"patient_id": "P-000001", "phone": "+919800000101",
                                         "email": "asha.verma@example.org", "preferred_channel": "sms",
                                         "preferred_language": "en", "notifications_consent": True})
    return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "nope", "details": None}})


def call(args, caller=PAT):
    return asyncio.run(server.call("get_patient_contact", args, agent="concierge", caller=caller, correlation_id="c-1"))


def test_contact_is_masked():
    backend.set_transport(httpx.MockTransport(handler))
    r = call({"patient_id": "P-000001"})
    d = r["data"]
    assert d["phone_masked"] == "+91******0101" and "98000" not in str(d)
    assert d["email_masked"] == "a***@example.org" and "phone" not in d and "email" not in d
    assert call({"patient_id": "P-000002"})["error"]["details"]["reason"] == "forbidden_scope"
