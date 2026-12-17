"""Event consumers (subscription notification-service). Handlers run in the BaseConsumer transaction."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from common import logging as shlog
from common.events.consumer import BaseConsumer
from services.notification.app import logic, service
from services.notification.app.models import AppointmentMark, ScheduledNotification

log = shlog.get_logger("notification")


def ts(v: str) -> datetime:
    return datetime.strptime(v.replace("Z", "")[:19], "%Y-%m-%dT%H:%M:%S")


def _evt(session: Session, env: dict, template: str, rtype: str, ref: str, params: dict, *, key: str | None = None,
         urgency: str = "normal", related: tuple[str, str] | None = None):
    return service.send(session, key=key or f"evt-{env['event_id']}-{template}", recipient_type=rtype, ref=ref,
                        template_code=template, params=params, urgency=urgency, related=related,
                        correlation_id=env["correlation_id"])


def _when(v: str) -> dict:
    d = ts(v)
    return {"date": d.strftime("%Y-%m-%d"), "time": d.strftime("%H:%M") + " UTC"}


def on_patient_registered(s: Session, env: dict) -> None:
    d = env["data"]
    if d.get("consent_recorded") is False:
        return
    _evt(s, env, "registration_welcome", "patient", d["patient_id"], {"name": "patient"})


def _stale(s: Session, env: dict, aid: str, status: str) -> bool:
    at = ts(env["occurred_at"])
    m = s.get(AppointmentMark, aid)
    if m is not None and m.last_event_at > at:
        return True
    if m is None:
        s.add(AppointmentMark(appointment_id=aid, last_event_at=at, status=status))
    else:
        m.last_event_at, m.status = at, status
    return False


def _cancel_rows(s: Session, aid: str) -> int:
    n = s.execute(update(ScheduledNotification).where(ScheduledNotification.appointment_id == aid,
                                                      ScheduledNotification.status == "pending")
                  .values(status="cancelled")).rowcount
    if n:
        log.info("reminder.cancelled", appointment_id=aid, count=n)
    return n


def _make_rows(s: Session, env: dict, d: dict) -> None:
    slot = ts(d["slot_start"])
    for kind, send_at in logic.reminder_rows(slot, ts(env["occurred_at"]), service.reminder_offsets()):
        exists = s.scalar(select(ScheduledNotification.id).where(
            ScheduledNotification.appointment_id == d["appointment_id"], ScheduledNotification.kind == kind,
            ScheduledNotification.slot_start == slot))
        if exists:
            continue
        s.add(ScheduledNotification(appointment_id=d["appointment_id"], patient_id=d["patient_id"], kind=kind,
                                    slot_start=slot, send_at=send_at, correlation_id=env["correlation_id"]))
        log.info("reminder.scheduled", appointment_id=d["appointment_id"], kind=kind)
    s.flush()


def _appt_params(d: dict) -> dict:
    return {"appointment_id": d["appointment_id"], **_when(d["slot_start"])}


def on_booked(s: Session, env: dict) -> None:
    d = env["data"]
    if _stale(s, env, d["appointment_id"], "booked"):
        return
    _evt(s, env, "appointment_confirmation", "patient", d["patient_id"], _appt_params(d),
         related=("appointment", d["appointment_id"]))
    _make_rows(s, env, d)


def on_rescheduled(s: Session, env: dict) -> None:
    d = env["data"]
    if _stale(s, env, d["appointment_id"], "booked"):
        return
    _cancel_rows(s, d["appointment_id"])
    _evt(s, env, "appointment_rescheduled", "patient", d["patient_id"], _appt_params(d),
         related=("appointment", d["appointment_id"]))
    _make_rows(s, env, d)


def on_cancelled(s: Session, env: dict) -> None:
    d = env["data"]
    if _stale(s, env, d["appointment_id"], "cancelled"):
        return
    _cancel_rows(s, d["appointment_id"])
    _evt(s, env, "appointment_cancelled", "patient", d["patient_id"], _appt_params(d),
         related=("appointment", d["appointment_id"]))


def on_lab_result(s: Session, env: dict) -> None:
    d = env["data"]
    _evt(s, env, "lab_result_ready", "doctor", d["doctor_id"], {"order_id": d["order_id"], "result_ref": d["result_ref"]},
         related=("lab_order", d["order_id"]))


def on_critical(s: Session, env: dict) -> None:
    d = env["data"]
    _evt(s, env, "critical_lab_alert", "doctor", d["doctor_id"],
         {"alert_id": d["alert_id"], "order_id": d["order_id"], "test_code": d["test_code"],
          "direction": d.get("direction", "")},
         key=f"critical-{d['alert_id']}", urgency="urgent", related=("critical_alert", d["alert_id"]))


def on_overdue(s: Session, env: dict) -> None:
    d = env["data"]
    _evt(s, env, "critical_lab_overdue", "doctor", d["doctor_id"],
         {"alert_id": d["alert_id"], "order_id": d["order_id"], "test_code": d["test_code"]},
         key=f"critical-overdue-{d['alert_id']}", urgency="urgent", related=("critical_alert", d["alert_id"]))


def on_stock_low(s: Session, env: dict) -> None:
    d = env["data"]
    _evt(s, env, "stock_below_reorder", "role", "pharmacist",
         {"drug_id": d["drug_id"], "current_stock": d["current_stock"], "reorder_level": d["reorder_level"]})


def on_admitted(s: Session, env: dict) -> None:
    d = env["data"]
    _evt(s, env, "admission_notice", "patient", d["patient_id"],
         {"admission_id": d["admission_id"], "ward_type": d.get("ward_type", "")},
         related=("admission", d["admission_id"]))


def on_discharged(s: Session, env: dict) -> None:
    d = env["data"]
    _evt(s, env, "discharge_notice", "patient", d["patient_id"], {"admission_id": d["admission_id"]},
         related=("admission", d["admission_id"]))


def on_invoice(s: Session, env: dict) -> None:
    d = env["data"]
    _evt(s, env, "invoice_ready", "patient", d["patient_id"], {"invoice_id": d["invoice_id"]},
         related=("invoice", d["invoice_id"]))


def on_payment(s: Session, env: dict) -> None:
    d = env["data"]
    _evt(s, env, "payment_receipt", "patient", d["patient_id"],
         {"payment_id": d["payment_id"], "invoice_id": d["invoice_id"]}, related=("invoice", d["invoice_id"]))


HANDLERS = {
    "PatientRegistered": on_patient_registered, "AppointmentBooked": on_booked,
    "AppointmentRescheduled": on_rescheduled, "AppointmentCancelled": on_cancelled,
    "LabResultReady": on_lab_result, "CriticalLabValueDetected": on_critical,
    "CriticalLabValueOverdue": on_overdue, "StockBelowReorderLevel": on_stock_low,
    "PatientAdmitted": on_admitted, "PatientDischarged": on_discharged, "InvoiceGenerated": on_invoice,
    "PaymentReceived": on_payment,
}


def make_consumer() -> BaseConsumer:
    return BaseConsumer("notification-service", dict(HANDLERS))
