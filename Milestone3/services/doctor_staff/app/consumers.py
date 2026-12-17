"""Appointment-event consumer: mirrors slots.status (03 section 3.2 row 5). Idempotent via BaseConsumer.

Order tolerance: slots.last_event_at holds the occurred_at of the last applied event; an older event is ignored
(event.stale). The mirror is never trusted for double-booking (appointment-service owns that guard)."""
from __future__ import annotations

from sqlalchemy.orm import Session

from common import logging as shlog
from common.db import utcnow
from common.events.consumer import BaseConsumer

from . import logic
from .models import Doctor, Slot

log = shlog.get_logger("doctor_staff.consumer")
SUBSCRIPTION = "doctor-staff-service"


def _apply(session: Session, slot_id: str, status: str, occurred, data: dict | None = None) -> None:
    """Set a mirror status honouring last_event_at; `data` allows upsert of an unknown slot (booked only)."""
    slot = session.get(Slot, slot_id)
    if slot is None:
        if status == "booked" and data and session.get(Doctor, data["doctor_id"]) is not None:
            session.add(Slot(slot_id=slot_id, doctor_id=data["doctor_id"], start_at=logic.parse_event_ts(data["slot_start"]),
                             end_at=logic.parse_event_ts(data["slot_end"]), status="booked", last_event_at=occurred,
                             created_at=utcnow(), updated_at=utcnow()))
            log.info("slot.mirrored", status="booked")
        return
    if slot.last_event_at and occurred < slot.last_event_at:
        log.info("event.stale", event_type="appointment", status="ignored")
        return
    if status == "free" and slot.status == "blocked":
        slot.last_event_at = occurred
        return
    if status == "free" and slot.status == "booked" and slot.start_at <= logic.now_utc():
        slot.last_event_at = occurred
        return
    slot.status, slot.updated_at, slot.last_event_at = status, utcnow(), occurred
    log.info("slot.mirrored", status=status)


def on_booked(session: Session, env: dict) -> None:
    d = env["data"]
    _apply(session, d["slot_id"], "booked", logic.parse_event_ts(env["occurred_at"]), d)


def on_rescheduled(session: Session, env: dict) -> None:
    d, t = env["data"], logic.parse_event_ts(env["occurred_at"])
    _apply(session, d["previous_slot_id"], "free", t)
    _apply(session, d["slot_id"], "booked", t, d)


def on_cancelled(session: Session, env: dict) -> None:
    _apply(session, env["data"]["slot_id"], "free", logic.parse_event_ts(env["occurred_at"]))


def on_no_show(session: Session, env: dict) -> None:
    """Stays unavailable (not re-offered): keep `booked`, just record the event time."""
    d = env["data"]
    _apply(session, d["slot_id"], "booked", logic.parse_event_ts(env["occurred_at"]), d)


def make_consumer() -> BaseConsumer:
    return BaseConsumer(SUBSCRIPTION, {
        "AppointmentBooked": on_booked, "AppointmentRescheduled": on_rescheduled,
        "AppointmentCancelled": on_cancelled, "AppointmentNoShow": on_no_show}, topic="appointment-events")
