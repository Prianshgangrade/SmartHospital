"""Orchestrator event-inbox consumers (D36, 06 7.6).

Subscriptions:
  lab-results-agent       <- LabResultReady, CriticalLabValueDetected
  pharmacy-safety-agent   <- PrescriptionIssued
  clinical-docs-agent     <- EncounterClosed
  billing-insurance-agent <- InvoiceGenerated
  operations-agent        <- appointment/stock/admission events -> rate-limited surge_check
"""
from __future__ import annotations

import json
import time
from datetime import datetime

from sqlalchemy import DateTime, String, Text, UniqueConstraint, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from agents.orchestrator.rest import service_token
from common import config
from common import logging as shlog
from common.db import Base, utcnow
from common.errors import AppError
from common.events.consumer import BaseConsumer
from common.ids import new_id

log = shlog.get_logger("orchestrator.inbox")

# Scopes per agent subscription (05 1.5 / 1.7)
AGENT_SCOPES: dict[str, list[str]] = {
    "lab_results": ["lab:read", "lab:draft:write", "notify:send"],
    "pharmacy_safety": ["pharmacy:rx:read", "pharmacy:stock:read", "emr:read"],
    "clinical_docs": ["emr:read", "emr:draft:write"],
    "billing_insurance": ["billing:read", "billing:claim:precheck", "notify:send"],
    "operations": ["ops:read"],
}


class AgentEventInbox(Base):
    __tablename__ = "agent_event_inbox"
    __table_args__ = (UniqueConstraint("event_id", "agent"),)
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(40), index=True)
    agent: Mapped[str] = mapped_column(String(32))
    event_type: Mapped[str] = mapped_column(String(48))
    status: Mapped[str] = mapped_column(String(16), default="received")
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


_last_surge_check = {"ts": 0.0}


def build_inbox_consumers(svc) -> list[BaseConsumer]:
    """Create the 5 BaseConsumer instances for the orchestrator (D36)."""

    def _run_agent_event(s: Session, env: dict, agent: str, skill: str, agent_input: dict,
                         context: dict | None = None, chain: str | None = None) -> dict:
        eid = env["event_id"]
        if s.scalar(select(AgentEventInbox).where(AgentEventInbox.event_id == eid, AgentEventInbox.agent == agent)):
            return {"skipped": "duplicate"}
        row = AgentEventInbox(event_id=eid, agent=agent, event_type=env["event_type"], status="received")
        s.add(row)
        s.flush()
        tok = service_token(AGENT_SCOPES.get(agent, [])) or ""
        try:
            res = svc.run_event(
                agent=agent,
                skill=skill,
                agent_input=agent_input,
                context=context or {},
                conversation_id=f"CV-ev-{eid}",
                correlation_id=env.get("correlation_id") or new_id("c-"),
                traceparent=env.get("traceparent"),
                token=tok,
                chain=chain,
                scopes=AGENT_SCOPES.get(agent, []),
            )
            row.status = "done"
            row.result_json = json.dumps({
                "status": res.get("status"),
                "approval_task_id": res.get("approval_task_id"),
                "run_id": res.get("run_id"),
            })
            return res
        except AppError as exc:
            row.status = "failed"
            if exc.code in ("LLM_RATE_LIMIT", "LLM_TIMEOUT", "DEP_UNAVAILABLE", "DEP_TIMEOUT"):
                raise  # transient -> broker redelivers
            row.result_json = json.dumps({"error": exc.code})
            return {"status": "FAILED", "error": exc.code}

    def on_lab_ready(s: Session, env: dict) -> None:
        d = env.get("data") or {}
        _run_agent_event(
            s, env, "lab_results", "review_result",
            {"order_id": d["order_id"], "patient_id": d.get("patient_id"), "trigger_event": "LabResultReady"},
            {"order_id": d["order_id"], "patient_id": d.get("patient_id")},
        )

    def on_lab_critical(s: Session, env: dict) -> None:
        d = env.get("data") or {}
        crit = (d.get("critical") or [{}])[0]
        _run_agent_event(
            s, env, "lab_results", "critical_alert",
            {
                "alert_id": d["alert_id"],
                "order_id": d["order_id"],
                "patient_id": d.get("patient_id"),
                "test_code": crit.get("test_code") or d.get("test_code"),
                "direction": d.get("direction"),
            },
            {"order_id": d["order_id"], "patient_id": d.get("patient_id")},
        )

    def on_prescription(s: Session, env: dict) -> None:
        d = env.get("data") or {}
        _run_agent_event(
            s, env, "pharmacy_safety", "check_prescription",
            {"prescription_id": d["prescription_id"], "patient_id": d.get("patient_id")},
            {"prescription_id": d["prescription_id"], "patient_id": d.get("patient_id")},
        )

    def on_encounter_closed(s: Session, env: dict) -> None:
        d = env.get("data") or {}
        _run_agent_event(
            s, env, "clinical_docs", "encounter_summary",
            {"encounter_id": d["encounter_id"], "patient_id": d.get("patient_id"), "admission_id": d.get("admission_id")},
            {"encounter_id": d["encounter_id"], "patient_id": d.get("patient_id"), "admission_id": d.get("admission_id")},
        )

    def on_invoice_generated(s: Session, env: dict) -> None:
        d = env.get("data") or {}
        inv_type = str(d.get("invoice_type") or d.get("type") or "opd").lower()
        ddate = str(env.get("occurred_at") or utcnow().isoformat())[:10]
        if inv_type == "ipd":
            _run_agent_event(
                s, env, "billing_insurance", "precheck_claim",
                {"invoice_id": d["invoice_id"], "patient_id": d.get("patient_id")},
                {
                    "invoice_id": d["invoice_id"],
                    "patient_id": d.get("patient_id"),
                    "admission_id": d.get("admission_id"),
                    "discharge_date": ddate,
                },
                chain="discharge_b",
            )
        else:
            _run_agent_event(
                s, env, "billing_insurance", "explain_bill",
                {"invoice_id": d["invoice_id"], "patient_id": d.get("patient_id")},
                {"invoice_id": d["invoice_id"], "patient_id": d.get("patient_id")},
            )

    def on_surge_event(s: Session, env: dict) -> None:
        eid = env["event_id"]
        if s.scalar(select(AgentEventInbox).where(AgentEventInbox.event_id == eid, AgentEventInbox.agent == "operations")):
            return
        min_iv = config.get_float("SURGE_CHECK_MIN_INTERVAL_SEC", 300.0)
        now_mono = time.monotonic()
        if now_mono - _last_surge_check["ts"] < min_iv:
            s.add(AgentEventInbox(event_id=eid, agent="operations", event_type=env["event_type"], status="done",
                                  result_json=json.dumps({"skipped": "rate_limited"})))
            return
        _last_surge_check["ts"] = now_mono
        res = _run_agent_event(s, env, "operations", "surge_check", {"window_hours": 24})
        if isinstance(res, dict) and ((res.get("result") or {}).get("surge") or {}).get("active"):
            log.warning("surge.detected", event_type=env["event_type"], status="active")

    ops_handlers = {
        et: on_surge_event
        for et in (
            "AppointmentBooked", "AppointmentRescheduled", "AppointmentCancelled",
            "AppointmentNoShow", "PatientCheckedIn", "StockBelowReorderLevel",
            "PatientAdmitted", "PatientDischarged", "AdmissionCancelled",
        )
    }

    return [
        BaseConsumer("lab-results-agent", {"LabResultReady": on_lab_ready, "CriticalLabValueDetected": on_lab_critical}),
        BaseConsumer("pharmacy-safety-agent", {"PrescriptionIssued": on_prescription}),
        BaseConsumer("clinical-docs-agent", {"EncounterClosed": on_encounter_closed}),
        BaseConsumer("billing-insurance-agent", {"InvoiceGenerated": on_invoice_generated}),
        BaseConsumer("operations-agent", ops_handlers),
    ]
