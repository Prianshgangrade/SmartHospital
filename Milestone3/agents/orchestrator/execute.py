"""The orchestrator's only write path (06 7.4): approved/overridden decisions -> R6-R9 with the APPROVER's JWT."""
from __future__ import annotations

from agents.orchestrator.rest import Rest


def execute_decision(rest: Rest, req: dict, decision: dict, token: str | None, context: dict,
                     correlation_id: str = "c-orchestrator") -> dict:
    kind, d = req["action_kind"], decision["decision"]
    ref = req.get("draft_ref") or ""
    draft = req.get("draft") or {}
    edited = decision.get("edited_text")
    x = {"X-Correlation-Id": correlation_id}

    def done(service: str, op: str) -> dict:
        return {"service": service, "operation": op, "ref": ref or None, "status": "done"}

    def skipped(service: str = "none", op: str = "none") -> dict:
        return {"service": service, "operation": op, "ref": ref or None, "status": "skipped"}

    if kind in ("encounter_summary", "discharge_summary"):
        if d == "reject":
            return skipped("emr", "em23")
        rest.request("POST", "EMR", f"/v1/summary-drafts/{ref}/approve", token, json={"edited_text": edited} if edited else {},
                     extra=x)
        return done("emr", "em23")
    if kind == "lab_explanation_release":
        if d == "reject":
            return skipped("lab", "lb7")
        rest.request("POST", "LAB", f"/v1/lab/orders/{ref}/release", token,
                     json={"explanation_text": edited} if edited else {}, extra=x)
        return done("lab", "lb7")
    if kind == "pharmacy_warning_decision":
        refs = [w.get("warning_id") for w in draft.get("warnings", []) if isinstance(w, dict) and w.get("warning_id")]
        body = {"decision": d, "reason": decision.get("reason"), "warning_refs": refs}
        rest.request("POST", "PHARMACY", f"/v1/pharmacy/queue/{ref}/verify", token, json=body, extra=x)
        return done("pharmacy", "ph3")
    if kind == "claim_submission":
        if d == "reject":
            return skipped("billing", "bl14")
        inv = draft.get("invoice_id") or context.get("invoice_id")
        rest.request("POST", "BILLING", "/v1/claims", token,
                     json={"invoice_id": inv, "precheck_id": draft.get("precheck_ref") or draft.get("precheck_id")}, extra=x)
        return done("billing", "bl14")
    return skipped()  # triage_red_flag_ack
