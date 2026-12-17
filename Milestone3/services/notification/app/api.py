"""notification REST (02 section 10: nt1-nt8)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from common import auth
from common.audit import write_audit
from common.db import get_session, utcnow
from common.errors import (
    InvalidStateError,
    NotFoundError,
    RuleViolationError,
    ValidationAppError,
)
from common.idempotency import idem_lookup, idem_store, require_idempotency_key
from common.pagination import PageParams, paginate
from common.pseudonym import patient_ref
from services.notification.app import logic, service
from services.notification.app.models import Notification, ScheduledNotification, Template
from services.notification.app.schemas import NotificationIn, TemplateIn

router = APIRouter(tags=["notification"])
PURPOSES = {"registration", "scheduling", "treatment", "diagnostics", "dispensing", "billing", "bed_management",
            "operations", "self_service", "security_admin"}
send_dep = auth.require_scope("notify:send", roles=("administrator", "doctor", "lab_technician"))
read_dep = auth.require_role("administrator", "doctor", "patient")
list_dep = auth.require_role("administrator", "patient")
admin_dep = auth.require_role("administrator")


def audit(session: Session, request: Request, user, action: str, rtype: str, rid: str | None = None,
          pid: str | None = None) -> None:
    p = request.headers.get("x-purpose") or "operations"
    if p not in PURPOSES:
        raise ValidationAppError("unknown purpose", [{"field": "X-Purpose", "issue": "unknown value"}])
    write_audit(session, user, action, (rtype, rid), purpose=p, patient_ref=patient_ref(pid))


def _pid(n: Notification) -> str | None:
    return n.recipient_ref if n.recipient_type == "patient" else None


def _tmpl(t: Template) -> dict:
    return {"template_code": t.template_code, "channel": t.channel, "subject": t.subject, "body": t.body,
            "placeholders": logic.placeholders(t.subject, t.body), "updated_at": service._iso(t.updated_at)}


# ---- nt1 ------------------------------------------------------------------
@router.post("/v1/notifications", status_code=201)
def create(body: NotificationIn, request: Request, session: Session = Depends(get_session), user=Depends(send_dep)):
    key = require_idempotency_key(request)
    payload = body.model_dump()
    route = "/v1/notifications"
    hit = idem_lookup(session, key, user.sub, "POST", route, payload)
    if hit:
        return JSONResponse(hit[1], status_code=hit[0], headers={"Idempotent-Replay": "true"})
    admin = user.role == "administrator"
    n, created = service.send(
        session, key=key, recipient_type=body.recipient.type, ref=body.recipient.ref,
        template_code=body.template_code, params=body.params, channel=body.channel, urgency=body.urgency,
        related=(body.related.type, body.related.id) if body.related else None)
    out = service.serialize(n, admin)
    if created:
        audit(session, request, user, "write", "notification", n.notification_id, _pid(n))
    idem_store(session, key, user.sub, "POST", route, payload, 201, out)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        n = session.scalar(select(Notification).where(Notification.idempotency_key == key))
        out = service.serialize(n, admin)
        created = False
    if not created:
        return JSONResponse(out, status_code=201, headers={"Idempotent-Replay": "true"})
    return out


# ---- nt8 (before the {id} route) ----------------------------------------------
@router.get("/v1/notifications/schedule")
def schedule(request: Request, appointment_id: str | None = None, session: Session = Depends(get_session),
             user=Depends(admin_dep)):
    if not appointment_id:
        raise ValidationAppError("appointment_id required", [{"field": "appointment_id", "issue": "required"}])
    rows = session.scalars(select(ScheduledNotification).where(
        ScheduledNotification.appointment_id == appointment_id).order_by(ScheduledNotification.send_at,
                                                                         ScheduledNotification.id)).all()
    audit(session, request, user, "read", "scheduled_notification", appointment_id)
    session.commit()
    return {"items": [{"appointment_id": r.appointment_id, "kind": r.kind, "send_at": service._iso(r.send_at),
                       "status": r.status, "attempts": r.attempts} for r in rows]}


# ---- nt3 / nt2 ----------------------------------------------------------------
@router.get("/v1/notifications")
def list_notifications(request: Request, patient_id: str | None = None, status: str | None = None,
                       template_code: str | None = None, related_id: str | None = None,
                       correlation_id: str | None = None, params: PageParams = Depends(),
                       session: Session = Depends(get_session), user=Depends(list_dep)):
    if user.role == "patient":
        if patient_id and patient_id != user.patient_id:
            auth.patient_scope(user, patient_id)
        patient_id = user.patient_id
        auth.patient_scope(user, patient_id)
    q = select(Notification)
    if patient_id:
        q = q.where(Notification.recipient_type == "patient", Notification.recipient_ref == patient_id)
    for col, v in ((Notification.status, status), (Notification.template_code, template_code),
                   (Notification.related_id, related_id), (Notification.correlation_id, correlation_id)):
        if v:
            q = q.where(col == v)
    res = paginate(session, q.order_by(Notification.created_at.desc(), Notification.notification_id), params,
                   lambda n: service.serialize(n, user.role == "administrator"))
    audit(session, request, user, "read", "notification", None, patient_id)
    session.commit()
    return res


@router.get("/v1/notifications/{notification_id}")
def get_notification(notification_id: str, request: Request, session: Session = Depends(get_session),
                     user=Depends(read_dep)):
    n = session.get(Notification, notification_id)
    if n is None:
        raise NotFoundError("notification not found")
    if user.role == "patient":
        auth.patient_scope(user, _pid(n))
    audit(session, request, user, "read", "notification", n.notification_id, _pid(n))
    session.commit()
    return service.serialize(n, user.role == "administrator")


# ---- nt4 ------------------------------------------------------------------
@router.post("/v1/notifications/{notification_id}/retry")
def retry(notification_id: str, request: Request, session: Session = Depends(get_session), user=Depends(admin_dep)):
    n = session.get(Notification, notification_id)
    if n is None:
        raise NotFoundError("notification not found")
    if n.status != "failed":
        raise InvalidStateError("only failed notifications can be retried")
    n.status, n.attempts, n.last_error_code = "pending", 0, None
    service.attempt_delivery(session, n, utcnow(), count_lookup_errors=True)
    audit(session, request, user, "write", "notification", n.notification_id, _pid(n))
    session.commit()
    return service.serialize(n, True)


# ---- nt5-nt7 ------------------------------------------------------------------
@router.get("/v1/notification-templates")
def list_templates(params: PageParams = Depends(), session: Session = Depends(get_session), user=Depends(admin_dep)):
    return paginate(session, select(Template).order_by(Template.template_code), params, _tmpl)


@router.get("/v1/notification-templates/{template_code}")
def get_template(template_code: str, session: Session = Depends(get_session), user=Depends(admin_dep)):
    t = session.get(Template, template_code)
    if t is None:
        raise NotFoundError("template not found")
    return _tmpl(t)


@router.put("/v1/notification-templates/{template_code}")
def put_template(template_code: str, body: TemplateIn, request: Request, session: Session = Depends(get_session),
                 user=Depends(admin_dep)):
    bad = logic.unknown_placeholders(body.subject, body.body)
    if bad:
        raise RuleViolationError("unknown placeholder: " + ", ".join(bad))
    t = session.get(Template, template_code)
    if t is None:
        t = Template(template_code=template_code, channel=body.channel, subject=body.subject, body=body.body)
        session.add(t)
    t.channel, t.subject, t.body, t.updated_at = body.channel, body.subject, body.body, utcnow()
    audit(session, request, user, "write", "notification_template", template_code)
    session.commit()
    return _tmpl(t)
