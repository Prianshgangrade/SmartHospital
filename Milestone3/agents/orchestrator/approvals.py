"""Approval task lifecycle (06 7.4, D21): create (A23), list, expire. Decide lives in service.py (needs the graph)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from agents.orchestrator.models import ApprovalTask
from common import config, metrics
from common import logging as shlog
from common.db import add_failed_work, session_scope
from common.ids import new_id

log = shlog.get_logger("approvals")

# action_kind -> (required_role, allowed_decisions)
RULES: dict[str, tuple[str, tuple[str, ...]]] = {
    "encounter_summary": ("doctor", ("approve", "reject")),
    "discharge_summary": ("doctor", ("approve", "reject")),
    "lab_explanation_release": ("doctor", ("approve", "reject")),
    "pharmacy_warning_decision": ("pharmacist", ("approve", "override", "reject")),
    "claim_submission": ("billing_officer", ("approve", "reject")),
    "triage_red_flag_ack": ("nurse", ("approve", "reject")),
}
TEXT_KINDS = ("encounter_summary", "discharge_summary", "lab_explanation_release")


def timeout_min(kind: str) -> int:
    if kind == "triage_red_flag_ack":
        return config.get_int("APPROVAL_TIMEOUT_MIN_RED_FLAG", 5)
    return config.get_int("APPROVAL_TIMEOUT_MIN", 30)


def check_request(req: dict) -> bool:
    """Re-derive required_role / allowed_decisions from the table (06 7.2 output_guard); mismatch -> False."""
    rule = RULES.get(req.get("action_kind"))
    if rule is None or req.get("required_role") != rule[0]:
        return False
    return set(req.get("allowed_decisions") or rule[1]) <= set(rule[1])


def create_task(sf: sessionmaker, *, run_id: str, conversation_id: str, agent: str, req: dict, correlation_id: str,
                traceparent: str | None, now: datetime) -> str:
    """Idempotent per run_id. Returns the task id."""
    kind = req["action_kind"]
    role, decisions = RULES[kind]
    with session_scope(sf) as s:
        ex = s.scalar(select(ApprovalTask).where(ApprovalTask.run_id == run_id))
        if ex:
            return ex.task_id
        t = ApprovalTask(task_id=new_id("TASK"), run_id=run_id, conversation_id=conversation_id, agent=agent,
                         action_kind=kind, required_role=role, patient_id=req.get("patient_id"),
                         draft_ref=str(req.get("draft_ref") or "")[:64], draft_json=json.dumps(req.get("draft") or {}),
                         allowed_decisions_json=json.dumps(list(req.get("allowed_decisions") or decisions)),
                         status="pending", correlation_id=correlation_id, traceparent=traceparent, created_at=now,
                         due_at=now + timedelta(minutes=timeout_min(kind)))
        s.add(t)
        log.info("approval.created", agent=agent, operation=kind, ref=t.task_id)
        return t.task_id


def task_dict(t: ApprovalTask, detail: bool = False) -> dict[str, Any]:
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ") if d else None  # noqa: E731
    out = {"task_id": t.task_id, "run_id": t.run_id, "agent": t.agent, "action_kind": t.action_kind,
           "required_role": t.required_role, "patient_id": t.patient_id, "draft_ref": t.draft_ref, "status": t.status,
           "created_at": iso(t.created_at), "due_at": iso(t.due_at), "decided_by_sub": t.decided_by_sub,
           "decided_role": t.decided_role, "decided_at": iso(t.decided_at), "reason": t.reason}
    if detail:
        out["draft"] = json.loads(t.draft_json or "{}")
        out["allowed_decisions"] = json.loads(t.allowed_decisions_json)
    return out


def get_task(sf: sessionmaker, task_id: str) -> ApprovalTask | None:
    with session_scope(sf) as s:
        return s.get(ApprovalTask, task_id)


def mark_expired(s: Session, t: ApprovalTask, now: datetime) -> None:
    t.status = "expired"
    t.decided_at = None
    add_failed_work(s, "approval", t.task_id, "APPROVAL_EXPIRED", detail=f"{t.action_kind} expired", attempts=1)
    metrics.add("sh.agent.approvals", agent=t.agent, outcome="expired")
    metrics.observe("sh.agent.approval_wait_ms", max(0, int((now - t.created_at).total_seconds() * 1000)), agent=t.agent)
    log.warning("approval.expired", agent=t.agent, operation=t.action_kind, ref=t.task_id)


def due_tasks(sf: sessionmaker, now: datetime) -> list[str]:
    with session_scope(sf) as s:
        return [t.task_id for t in s.scalars(select(ApprovalTask).where(ApprovalTask.status == "pending",
                                                                       ApprovalTask.due_at <= now))]


def register_gauge(sf: sessionmaker) -> None:
    def cb():
        from sqlalchemy import func
        with session_scope(sf) as s:
            rows = s.execute(select(ApprovalTask.agent, func.count()).where(ApprovalTask.status == "pending")
                             .group_by(ApprovalTask.agent)).all()
        return [(float(n), {"agent": a}) for a, n in rows]
    try:
        metrics.register_gauge("sh.agent.approvals_pending", cb)
    except Exception:  # noqa: BLE001
        pass
