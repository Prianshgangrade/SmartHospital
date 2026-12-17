"""Endpoints on every service (02 section 0.8): GET /v1/audit, failed-work list/redrive/discard."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from common import auth
from common.db import AuditLog, FailedWork, get_session, utcnow
from common.errors import AppError, InvalidStateError, NotFoundError, ValidationAppError
from common.pagination import PageParams, paginate

router = APIRouter(tags=["platform"])


def _audit(r: AuditLog) -> dict:
    return {"audit_id": r.audit_id, "ts": r.ts.isoformat() + "Z", "actor_sub": r.actor_sub, "actor_role": r.actor_role,
            "via": r.via, "action": r.action, "resource_type": r.resource_type, "resource_id": r.resource_id,
            "patient_ref": r.patient_ref, "purpose": r.purpose, "outcome": r.outcome,
            "correlation_id": r.correlation_id, "trace_id": r.trace_id, "source_ip": r.source_ip}


def _fw(r: FailedWork) -> dict:
    return {"id": r.id, "kind": r.kind, "ref": r.ref, "error_code": r.error_code, "detail": r.detail,
            "attempts": r.attempts, "status": r.status, "created_at": r.created_at.isoformat() + "Z",
            "resolved_at": r.resolved_at.isoformat() + "Z" if r.resolved_at else None}


@router.get("/v1/audit")
def list_audit(params: PageParams = Depends(), session: Session = Depends(get_session),
               user: auth.User = Depends(auth.require_permission("audit:R")),
               actor_sub: str | None = None, action: str | None = None, resource_type: str | None = None,
               resource_id: str | None = None, patient_ref: str | None = None, outcome: str | None = None,
               from_: datetime | None = Query(None, alias="from"), to: datetime | None = None):
    q = select(AuditLog)
    for col, v in ((AuditLog.actor_sub, actor_sub), (AuditLog.action, action), (AuditLog.resource_type, resource_type),
                   (AuditLog.resource_id, resource_id), (AuditLog.patient_ref, patient_ref), (AuditLog.outcome, outcome)):
        if v:
            q = q.where(col == v)
    if from_:
        q = q.where(AuditLog.ts >= from_.replace(tzinfo=None))
    if to:
        q = q.where(AuditLog.ts <= to.replace(tzinfo=None))
    return paginate(session, q.order_by(AuditLog.ts.desc(), AuditLog.audit_id), params, _audit)


@router.get("/v1/admin/failed-work")
def list_failed(params: PageParams = Depends(), session: Session = Depends(get_session),
                user: auth.User = Depends(auth.require_permission("failwork:M")),
                kind: str | None = None, status: str = "failed"):
    q = select(FailedWork).where(FailedWork.status == status)
    if kind:
        q = q.where(FailedWork.kind == kind)
    return paginate(session, q.order_by(FailedWork.id.desc()), params, _fw)


def _get(session: Session, id_: int) -> FailedWork:
    row = session.get(FailedWork, id_)
    if row is None:
        raise NotFoundError("failed work not found")
    return row


@router.post("/v1/admin/failed-work/{id_}/redrive")
def redrive(id_: int, request: Request, session: Session = Depends(get_session),
            user: auth.User = Depends(auth.require_permission("failwork:M"))):
    row = _get(session, id_)
    if row.status != "failed":
        raise InvalidStateError("not in failed state")
    if row.kind != "event" or not row.envelope_json:
        raise InvalidStateError("cannot be re-driven")
    env = json.loads(row.envelope_json)
    try:
        for c in getattr(request.app.state, "consumers", []):
            if env.get("event_type") in c.handlers:
                c.redrive(session, env)
                break
        else:
            raise InvalidStateError("no handler for event")
        row.status, row.resolved_at = "resolved", utcnow()
        from common.audit import write_audit
        write_audit(session, user, "write", ("failed_work", str(row.id)), purpose="security_admin")
        session.commit()
    except AppError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        row = _get(session, id_)
        row.attempts += 1
        session.commit()
        raise AppError("re-drive failed", code="DEP_UNAVAILABLE")
    return _fw(row)


@router.post("/v1/admin/failed-work/{id_}/discard")
def discard(id_: int, body: dict[str, Any] = Body(...), session: Session = Depends(get_session),
            user: auth.User = Depends(auth.require_permission("failwork:M"))):
    reason = body.get("reason")
    if not isinstance(reason, str) or not 1 <= len(reason) <= 500:
        raise ValidationAppError("reason required", [{"field": "reason", "issue": "length 1..500"}])
    row = _get(session, id_)
    if row.status != "failed":
        raise InvalidStateError("not in failed state")
    row.status, row.resolved_at, row.detail = "discarded", utcnow(), reason[:300]
    from common.audit import write_audit
    write_audit(session, user, "write", ("failed_work", str(row.id)), purpose="security_admin")
    session.commit()
    return _fw(row)
