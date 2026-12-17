"""Scheduler loop (D17): no-show detection (05 4.4) and waiting-list offer expiry (02 section 4). Idempotent passes."""
from __future__ import annotations

import threading

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from common import config, metrics
from common import logging as shlog
from common.db import session_scope, utcnow
from common.events.outbox import add_event
from services.appointment.app import logic
from services.appointment.app.models import Appointment, WaitingEntry
from services.appointment.app.schemas import ts

log = shlog.get_logger("scheduler")


def run_noshow(sf: sessionmaker, now=None) -> int:
    now = now or utcnow()
    with session_scope(sf) as s:
        ids = [a.appointment_id for a in s.scalars(select(Appointment).where(
            Appointment.status == "booked", Appointment.checked_in_at.is_(None))).all()
            if logic.no_show_due(a.status, a.checked_in_at, a.slot_end, now)]
    n = 0
    for aid in ids:  # one transaction per appointment
        with session_scope(sf) as s:
            a = s.get(Appointment, aid)
            if a is None or not logic.no_show_due(a.status, a.checked_in_at, a.slot_end, now):
                continue
            a.status, a.version = "no_show", a.version + 1
            add_event(s, "AppointmentNoShow",
                      {"appointment_id": a.appointment_id, "patient_id": a.patient_id, "doctor_id": a.doctor_id,
                       "department_id": a.department_id, "appointment_version": a.version, "slot_id": a.slot_id,
                       "slot_start": ts(a.slot_start), "slot_end": ts(a.slot_end)},
                      patient_id=a.patient_id, correlation_id=f"c-ns-{a.appointment_id}")
            code = a.department_code or a.department_id
        metrics.record_noshow(code)
        log.info("appointment.no_show", operation="noshow_job", status="no_show")
        n += 1
    return n


def run_offers(sf: sessionmaker, now=None) -> int:
    """Expire unaccepted offers (then offer the slot onward) and entries whose date window passed."""
    from services.appointment.app.api import _offer_slot
    now = now or utcnow()
    n = 0
    with session_scope(sf) as s:
        for w in s.scalars(select(WaitingEntry).where(WaitingEntry.status == "offered")).all():
            if w.offer_expires_at and now > w.offer_expires_at:
                slot_id, start, doc = w.offered_slot_id, w.offered_slot_start, w.offered_doctor_id
                w.status = "expired"
                s.flush()
                _offer_slot(s, w.department_id, doc, slot_id, start, now)
                n += 1
        today = logic.local_date(now)
        for w in s.scalars(select(WaitingEntry).where(WaitingEntry.status == "waiting")).all():
            if today > w.latest_date:
                w.status = "expired"
                n += 1
    return n


class Scheduler:
    def __init__(self, sf: sessionmaker):
        self.sf, self._stop, self._t = sf, threading.Event(), None

    def _loop(self) -> None:
        interval = config.get_float("SCHEDULER_INTERVAL_SEC", 30)
        while not self._stop.wait(interval):
            for fn in (run_noshow, run_offers):
                try:
                    fn(self.sf)
                except Exception as e:  # keep the loop alive
                    log.error("scheduler.error", error_code="INTERNAL_ERROR", exc=e)

    def start(self) -> None:
        self._t = threading.Thread(target=self._loop, daemon=True, name="appointment-scheduler")
        self._t.start()

    def stop(self) -> None:
        self._stop.set()
        if self._t:
            self._t.join(timeout=3)
