"""Orchestrator REST endpoints or1..or12 (02 section 11)."""
from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agents.orchestrator import approvals
from agents.orchestrator.models import ApprovalTask, OpsBrief
from common import auth
from common import logging as shlog
from common.audit import write_audit
from common.db import get_session
from common.errors import ForbiddenError, NotFoundError, ValidationAppError
from common.pagination import PageParams, paginate
from common.pseudonym import patient_ref

router = APIRouter(prefix="/v1", tags=["orchestrator"])


def _svc(request: Request):
    return request.app.state.orchestrator


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = None
    context: dict[str, Any] | None = None


class DecisionIn(BaseModel):
    decision: str
    reason: str | None = None
    edited_text: str | None = None


class BriefIn(BaseModel):
    window_hours: int = Field(24, ge=1, le=72)


@router.post("/chat")
def post_chat(body: ChatIn, request: Request, user: auth.User = Depends(auth.current_user),
              session: Session = Depends(get_session)):
    cid = shlog.get_correlation_id()
    tp = request.headers.get("traceparent")
    resp = _svc(request).chat(
        user,
        body.message,
        conversation_id=body.conversation_id,
        context=body.context,
        correlation_id=cid,
        traceparent=tp,
    )
    pid = (body.context or {}).get("patient_id") or user.patient_id
    write_audit(session, user, "write", ("chat", resp["conversation_id"]), purpose="agent_run",
                patient_ref=patient_ref(pid))
    session.commit()
    return resp


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: str, request: Request, limit: int = Query(50, ge=1, le=200),
                     user: auth.User = Depends(auth.current_user), session: Session = Depends(get_session)):
    if user.role == "sre":
        raise ForbiddenError("access denied")
    out = _svc(request).get_conversation(user, conversation_id, limit=limit)
    write_audit(session, user, "read", ("conversation", conversation_id), purpose="agent_run")
    session.commit()
    return out


@router.get("/runs/{run_id}")
def get_run(run_id: str, request: Request, user: auth.User = Depends(auth.current_user)):
    return _svc(request).get_run(user, run_id)


@router.get("/approvals")
def list_approvals(
    request: Request,
    status: str = "pending",
    role: str | None = None,
    patient_id: str | None = None,
    page: PageParams = Depends(),
    user: auth.User = Depends(auth.require_role("doctor", "pharmacist", "billing_officer", "nurse", "administrator")),
    session: Session = Depends(get_session),
):
    if user.role != "administrator":
        if role and role != user.role:
            raise ForbiddenError("cannot read another role's queue")
        eff_role = user.role
    else:
        eff_role = role
    q = select(ApprovalTask)
    if status:
        q = q.where(ApprovalTask.status == status)
    if eff_role:
        q = q.where(ApprovalTask.required_role == eff_role)
    if patient_id:
        q = q.where(ApprovalTask.patient_id == patient_id)
    q = q.order_by(ApprovalTask.due_at, ApprovalTask.task_id)
    res = paginate(session, q, page, lambda t: approvals.task_dict(t, detail=False))
    write_audit(session, user, "read", ("approval_queue", eff_role), purpose="agent_run",
                patient_ref=patient_ref(patient_id))
    session.commit()
    return res


@router.get("/approvals/{task_id}")
def get_approval(
    task_id: str,
    request: Request,
    user: auth.User = Depends(auth.require_role("doctor", "pharmacist", "billing_officer", "nurse", "administrator")),
    session: Session = Depends(get_session),
):
    t = session.get(ApprovalTask, task_id)
    if t is None:
        raise NotFoundError("approval task not found")
    if user.role != "administrator" and user.role != t.required_role:
        raise ForbiddenError("access denied")
    write_audit(session, user, "read", ("approval", task_id), purpose="agent_run", patient_ref=patient_ref(t.patient_id))
    session.commit()
    return approvals.task_dict(t, detail=True)


@router.post("/approvals/{task_id}/decision")
def decide_approval(
    task_id: str,
    body: DecisionIn,
    request: Request,
    user: auth.User = Depends(auth.require_role("doctor", "pharmacist", "billing_officer", "nurse")),
    session: Session = Depends(get_session),
):
    if body.decision not in ("approve", "reject", "override"):
        raise ValidationAppError("invalid decision", [{"field": "decision", "issue": "must be approve|reject|override"}])
    res = _svc(request).decide_approval(
        user,
        task_id,
        decision=body.decision,
        reason=body.reason,
        edited_text=body.edited_text,
    )
    write_audit(session, user, "write", ("approval", task_id), purpose="agent_run")
    session.commit()
    return res


@router.post("/operations/brief", status_code=201)
def create_brief(
    body: BriefIn,
    request: Request,
    user: auth.User = Depends(auth.require_role("administrator")),
    session: Session = Depends(get_session),
):
    brief = _svc(request).generate_brief(
        window_hours=body.window_hours,
        trigger="on_demand",
        caller={"sub": user.sub, "role": user.role, "scopes": list(user.scopes)},
        token=user.token or "",
        correlation_id=shlog.get_correlation_id(),
    )
    write_audit(session, user, "write", ("ops_brief", brief["brief_id"]), purpose="operations")
    session.commit()
    return brief


@router.get("/operations/briefs/latest")
def latest_brief(
    request: Request,
    user: auth.User = Depends(auth.require_role("administrator")),
    session: Session = Depends(get_session),
):
    b = session.scalars(select(OpsBrief).order_by(OpsBrief.generated_at.desc(), OpsBrief.brief_id.desc())).first()
    if b is None:
        raise NotFoundError("no brief found")
    return _svc(request).brief_dict(b)


@router.get("/operations/briefs/{brief_id}")
def get_brief(
    brief_id: str,
    request: Request,
    user: auth.User = Depends(auth.require_role("administrator")),
    session: Session = Depends(get_session),
):
    b = session.get(OpsBrief, brief_id)
    if b is None:
        raise NotFoundError("brief not found")
    return _svc(request).brief_dict(b)


@router.get("/agents")
def list_agents(request: Request, user: auth.User = Depends(auth.current_user)):
    return {"items": _svc(request).list_agents()}


@router.get("/agents/{agent}/card")
def agent_card(agent: str, request: Request, user: auth.User = Depends(auth.current_user)):
    return _svc(request).agent_card(agent)


@router.get("/admin/token-usage")
def token_usage(
    request: Request,
    day: date | None = None,
    user: auth.User = Depends(auth.require_role("administrator")),
):
    return _svc(request).token_usage(day)
