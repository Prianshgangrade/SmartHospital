"""lab-mcp tools (06 2.2): REST mapping only. get_result->lb5, get_reference_range->lb9,
save_explanation_draft->lb6, notify_doctor->lb11 (read alert) then nt1."""


from pydantic import BaseModel, Field

from common.errors import AppError
from common.mcp import ToolOutput, ToolSpec
from mcp_servers.backend import client, idem_key, rest


def _lab():
    return client("LAB_URL", "http://localhost:8106", "lab-service")


def _notif():
    return client("NOTIFICATION_URL", "http://localhost:8110", "notification-service")


class Source(BaseModel):
    title: str
    url: str


async def get_result(caller, order_id: str):
    d = await rest(_lab(), "GET", f"/v1/lab/orders/{order_id}/results", caller)
    return ToolOutput(d, {"kind": "record", "ref": f"result:{order_id}"})


async def get_reference_range(caller, test_code: str):
    d = await rest(_lab(), "GET", f"/v1/lab/reference-ranges/{test_code}", caller)
    return ToolOutput(d, {"kind": "record", "ref": f"range:{test_code}"})


async def save_explanation_draft(caller, order_id: str, text: str = Field(min_length=1, max_length=4000),
                                 sources: list[Source] = Field(default_factory=list, max_length=10)):
    args = {"order_id": order_id, "text": text, "sources": [s.model_dump() if hasattr(s, "model_dump") else s for s in sources]}
    d = await rest(_lab(), "POST", f"/v1/lab/orders/{order_id}/explanation-draft", caller,
                   body={"text": text, "sources": args["sources"]}, idem=idem_key("save_explanation_draft", args))
    # service answers status "draft"; the agent contract (05 4.x) names it EXPLANATION_DRAFTED
    return {"order_id": d.get("order_id", order_id), "status": "EXPLANATION_DRAFTED", "ai_generated": True,
            "created_at": d.get("created_at")}


async def notify_doctor(caller, alert_id: str):
    page = await rest(_lab(), "GET", "/v1/lab/critical-alerts", caller, params={"page_size": 100})
    items = page.get("items", []) if isinstance(page, dict) else (page or [])
    alert = next((a for a in items if a.get("alert_id") == alert_id), None)
    if alert is None:
        raise AppError("alert not found", code="NOT_FOUND")
    if str(alert.get("status", "")).lower() == "acknowledged":
        raise AppError("alert already acknowledged", {"rule": "already_acknowledged"}, code="INVALID_STATE")
    key = f"critical-{alert_id}"
    body = {"recipient": {"type": "doctor", "ref": alert["doctor_id"]}, "template_code": "critical_lab_alert",
            "params": {"alert_id": alert_id, "order_id": alert["order_id"]}, "urgency": "urgent",
            "related": {"type": "critical_alert", "id": alert_id}}
    resp, n = await rest(_notif(), "POST", "/v1/notifications", caller, body=body, idem=key, raw=True)
    return {"notification_id": n.get("notification_id"), "status": n.get("status"), "urgency": "urgent",
            "idempotency_key": key, "already_sent": resp.headers.get("Idempotent-Replay", "").lower() == "true"}


SPECS = [
    (ToolSpec(name="get_result", roles=["doctor", "lab_technician"], service_scope="lab:results:read", endpoint="lb5",
              description="Results of one lab order with reference ranges and flags."), get_result),
    (ToolSpec(name="get_reference_range", roles=["doctor", "nurse", "lab_technician"], service_scope="lab:ref:read",
              endpoint="lb9", description="Reference and critical range of one test."), get_reference_range),
    (ToolSpec(name="save_explanation_draft", roles=["doctor"], service_scope="lab:draft:write", write=True,
              endpoint="lb6", description="Store the patient-friendly explanation draft (not visible to the patient)."),
     save_explanation_draft),
    (ToolSpec(name="notify_doctor", roles=["lab_technician", "doctor"], service_scope="notify:send", write=True,
              endpoint="lb11,nt1", description="Critical value alert to the ordering doctor (idempotent per alert)."),
     notify_doctor),
]
