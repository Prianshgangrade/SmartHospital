"""Send engine: idempotent create + mock delivery + retry bookkeeping (05 4.3)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from common import config
from common import logging as shlog
from common.db import FailedWork, add_failed_work, utcnow
from common.errors import AppError, NotFoundError, RuleViolationError
from services.notification.app import contacts, logic
from services.notification.app.models import Notification, ScheduledNotification, Template

log = shlog.get_logger("notification")


def max_attempts() -> int:
    return config.get_int("NOTIFY_MAX_ATTEMPTS", 3)


def reminder_offsets() -> list[int]:
    raw = str(config.get("REMINDER_OFFSETS_MIN", "1440,120"))
    return [int(x) for x in raw.split(",") if x.strip().isdigit()]


def _sync_schedule(session: Session, n: Notification) -> None:
    row = session.scalar(select(ScheduledNotification).where(ScheduledNotification.notification_id == n.notification_id))
    if row is None:
        return
    row.attempts = n.attempts
    m = {"delivered": "sent", "sent": "sent", "failed": "failed", "cancelled": "cancelled"}
    if n.status in m:
        row.status = m[n.status]


def create_notification(session: Session, *, key: str, recipient_type: str, ref: str, template_code: str,
                        params: dict | None = None, channel: str = "auto", urgency: str = "normal",
                        related: tuple[str, str] | None = None, correlation_id: str | None = None
                        ) -> tuple[Notification, bool]:
    """Insert (not yet delivered) unless the idempotency key exists. Returns (row, created)."""
    existing = session.scalar(select(Notification).where(Notification.idempotency_key == key))
    if existing is not None:
        return existing, False
    t = session.get(Template, template_code)
    if t is None:
        raise NotFoundError("template not found")
    params = {k: str(v) for k, v in (params or {}).items()}
    missing = logic.missing_placeholders(logic.placeholders(t.subject, t.body), params)
    if missing:
        raise RuleViolationError("missing placeholder: " + ", ".join(missing))
    n = Notification(idempotency_key=key, recipient_type=recipient_type, recipient_ref=ref, channel_pref=channel,
                     template_code=template_code, urgency=urgency, related_type=related[0] if related else None,
                     related_id=related[1] if related else None,
                     correlation_id=correlation_id or shlog.get_correlation_id(), params_json=json.dumps(params),
                     rendered_subject=logic.render(t.subject, params), rendered_body=logic.render(t.body, params))
    session.add(n)
    session.flush()
    return n, True


def _contact(n: Notification) -> dict:
    r = contacts.get_resolver()
    if n.recipient_type == "patient":
        return r.patient(n.recipient_ref)
    if n.recipient_type == "doctor":
        return r.doctor(n.recipient_ref)
    return {"email": f"{n.recipient_ref}@hospital.invalid", "phone": None, "preferred_channel": "email"}


def _fail(session: Session, n: Notification, code: str, now: datetime, retry: bool = True) -> None:
    n.attempts += 1
    n.last_error_code = code
    log.warning("notification.failed", notification_id=n.notification_id, attempt=n.attempts, error_code=code)
    if retry and n.attempts < max_attempts():
        n.status = "pending"
        n.next_attempt_at = now + timedelta(seconds=logic.backoff_seconds(n.attempts))
    else:
        n.status, n.next_attempt_at = "failed", None
        add_failed_work(session, "notification", n.notification_id, "DEP_UNAVAILABLE" if retry else code,
                        f"notification failed after {n.attempts} attempts")


def attempt_delivery(session: Session, n: Notification, now: datetime | None = None, count_lookup_errors: bool = False
                     ) -> Notification:
    """One delivery attempt. Lookup errors propagate unless count_lookup_errors (scheduler/retry path)."""
    now = now or utcnow()
    try:
        c = _contact(n)
    except AppError as e:
        if not count_lookup_errors or e.code == "NOT_FOUND":
            if count_lookup_errors:
                _fail(session, n, "NOT_FOUND", now, retry=False)
                _sync_schedule(session, n)
                return n
            raise
        _fail(session, n, e.code, now)
        _sync_schedule(session, n)
        return n
    if n.recipient_type == "patient" and c.get("notifications_consent") is False:
        n.status, n.skip_reason, n.next_attempt_at = "cancelled", "no_consent", None
        _sync_schedule(session, n)
        return n
    t = session.get(Template, n.template_code)
    ch, addr = logic.pick_channel(n.channel_pref, t.channel if t else "any", c.get("preferred_channel"),
                                  c.get("phone"), c.get("email"))
    if ch is None:
        _fail(session, n, "NO_CONTACT", now, retry=False)
        _sync_schedule(session, n)
        return n
    n.channel = ch
    if logic.mock_provider_ok(ch, addr):
        n.attempts += 1
        n.status, n.sent_at, n.delivered_at, n.next_attempt_at, n.last_error_code = "delivered", now, now, None, None
        log.info("notification.sent", notification_id=n.notification_id, channel=ch)
        extra = {"alert_id": n.related_id} if n.related_type == "critical_alert" else {}
        log.info("notification.delivered", notification_id=n.notification_id, channel=ch, **extra)
        for fw in session.scalars(select(FailedWork).where(FailedWork.kind == "notification",
                                                            FailedWork.ref == n.notification_id,
                                                            FailedWork.status == "failed")):
            fw.status, fw.resolved_at = "resolved", now
    else:
        _fail(session, n, "PROVIDER_FAILED", now)
    _sync_schedule(session, n)
    return n


def send(session: Session, **kw) -> tuple[Notification, bool]:
    """Idempotent send: a repeated key never delivers twice."""
    n, created = create_notification(session, **kw)
    if created:
        attempt_delivery(session, n)
    return n, created


def serialize(n: Notification, admin: bool = False) -> dict:
    out = {"notification_id": n.notification_id, "recipient_type": n.recipient_type, "recipient_ref": n.recipient_ref,
           "channel": n.channel, "template_code": n.template_code, "urgency": n.urgency, "status": n.status,
           "attempts": n.attempts, "skip_reason": n.skip_reason, "related_type": n.related_type,
           "related_id": n.related_id, "correlation_id": n.correlation_id, "created_at": _iso(n.created_at),
           "sent_at": _iso(n.sent_at), "delivered_at": _iso(n.delivered_at), "last_error_code": n.last_error_code}
    if admin:
        out["rendered_subject"], out["rendered_body"] = n.rendered_subject, n.rendered_body
    return out


def _iso(d: datetime | None) -> str | None:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ") if d else None


def run_due(session_factory, now: datetime | None = None) -> dict:
    """Scheduler tick: due reminders -> send; pending notifications whose retry time passed -> retry."""
    now = now or utcnow()
    stats = {"reminders": 0, "retries": 0}
    with session_factory() as s:
        ids = s.scalars(select(ScheduledNotification.id).where(
            ScheduledNotification.status == "pending", ScheduledNotification.notification_id.is_(None),
            ScheduledNotification.send_at <= now).order_by(ScheduledNotification.send_at)).all()
    for rid in ids:
        with session_factory() as s:
            row = s.get(ScheduledNotification, rid)
            if row is None or row.status != "pending" or row.notification_id:
                continue
            if now >= row.slot_start:
                row.status = "cancelled"
                s.commit()
                continue
            epoch = int((row.slot_start - datetime(1970, 1, 1)).total_seconds())
            n, _ = create_notification(
                s, key=f"reminder-{row.appointment_id}-{row.kind}-{epoch}", recipient_type="patient",
                ref=row.patient_id, template_code=row.kind,
                params={"appointment_id": row.appointment_id, "date": row.slot_start.strftime("%Y-%m-%d"),
                        "time": row.slot_start.strftime("%H:%M") + " UTC"},
                related=("appointment", row.appointment_id), correlation_id=row.correlation_id)
            row.notification_id = n.notification_id
            if n.status == "pending" and n.attempts == 0:
                attempt_delivery(s, n, now, count_lookup_errors=True)
            _sync_schedule(s, n)
            s.commit()
            stats["reminders"] += 1
    with session_factory() as s:
        nids = s.scalars(select(Notification.notification_id).where(
            Notification.status == "pending", Notification.next_attempt_at.is_not(None),
            Notification.next_attempt_at <= now)).all()
    for nid in nids:
        with session_factory() as s:
            n = s.get(Notification, nid)
            if n is None or n.status != "pending":
                continue
            attempt_delivery(s, n, now, count_lookup_errors=True)
            s.commit()
            stats["retries"] += 1
    return stats
