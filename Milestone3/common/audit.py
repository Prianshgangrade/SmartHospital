"""Audit writer (D18): inserts into audit_log in the CALLER's transaction + one log line with audit=true."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from common import logging as shlog
from common.db import AuditLog
from common.telemetry import current_trace_id


def write_audit(session: Session, user: Any, action: str, resource: str | tuple | None = None,
                purpose: str | None = None, patient_ref: str | None = None, *, resource_id: str | None = None,
                outcome: str = "success", via: str | None = None, source_ip: str | None = None) -> AuditLog:
    """resource = 'encounter' or ('encounter', 'ENC-1'). user may be None or a common.auth.User."""
    rtype, rid = (resource if isinstance(resource, tuple) else (resource, resource_id))
    row = AuditLog(
        actor_sub=getattr(user, "sub", None), actor_role=getattr(user, "role", None),
        via=via or getattr(user, "via_agent", None), action=action, resource_type=rtype, resource_id=rid,
        patient_ref=patient_ref, purpose=purpose, outcome=outcome, correlation_id=shlog.get_correlation_id(),
        trace_id=current_trace_id(), source_ip=source_ip)
    session.add(row)
    shlog.get_logger("audit").audit("audit.record", patient_ref=patient_ref, user_role=row.actor_role,
                                    status=outcome, operation=f"{action} {rtype or ''}".strip())
    return row


record = write_audit
