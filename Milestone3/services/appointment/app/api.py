"""REST endpoints ap1..ap16 (02 section 4). Fixed paths are declared before `/{appointment_id}`."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from common import auth, metrics
from common import logging as shlog
from common.audit import write_audit
from common.auth import User
from common.db import get_session, utcnow
from common.errors import (
    ConflictError,
    InvalidStateError,
    NotFoundError,
    RuleViolationError,
    SlotNotAvailableError,
    ValidationAppError,
)
from common.events.outbox import add_event
from common.idempotency import idem_lookup, idem_store, require_idempotency_key
from common.pagination import PageParams, paginate
from common.pseudonym import patient_ref
from services.appointment.app import clients, logic
from services.appointment.app.models import Appointment, SlotClaim, WaitingEntry
from services.appointment.app.schemas import (
    BookIn,
    CancelIn,
    RescheduleIn,
    WaitingIn,
    WalkInIn,
    appointment_out,
    ts,
    waiting_out,
)

router = APIRouter()
PURPOSES = {"registration", "scheduling", "treatment", "diagnostics", "dispensing", "billing", "bed_management",
            "operations", "self_service", "security_admin"}
log = shlog.get_logger("appointment")


# ---------------------------------------------------------------- helpers
def _audit(s: Session, request: Request, user: User, action: str, rtype: str, rid: str | None, patient_id: str | None):
    purpose = request.headers.get("x-purpose")
    if purpose and purpose not in PURPOSES:
        raise ValidationAppError("unknown purpose", [{"field": "X-Purpose", "issue": "unknown value"}])
    purpose = purpose or ("self_service" if user.role == "patient" else "scheduling")
    write_audit(s, user, action, (rtype, rid), purpose=purpose, patient_ref=patient_ref(patient_id))


def _event_data(a: Appointment, **extra) -> dict:
    d = {"appointment_id": a.appointment_id, "patient_id": a.patient_id, "doctor_id": a.doctor_id,
         "department_id": a.department_id, "appointment_version": a.version}
    d.update(extra)
    return d


def _slot_fields(a: Appointment) -> dict:
    return {"slot_id": a.slot_id, "slot_start": ts(a.slot_start), "slot_end": ts(a.slot_end)}


def _get_appt(s: Session, appointment_id: str, user: User | None = None) -> Appointment:
    a = s.get(Appointment, appointment_id)
    if a is None:
        raise NotFoundError("appointment not found")
    if user is not None:
        auth.patient_scope(user, a.patient_id)
    return a


def _fetch_slot(slot_id: str, now: datetime, *, offered: bool = False) -> dict:
    """R1 read: slot must exist (404 propagates), be free (offered slots: only not blocked) and bookable."""
    slot = clients.get_doctor_client().get_slot(slot_id)
    status = slot.get("status")
    if status == "blocked" or (not offered and status != "free"):
        raise SlotNotAvailableError("slot is not available")
    start = logic.parse_ts(slot["start"])
    if not logic.slot_bookable(start, now):
        raise SlotNotAvailableError("slot is not available")
    return {"slot_id": slot["slot_id"], "doctor_id": slot["doctor_id"], "department_id": slot["department_id"],
            "department_code": slot.get("department_code") or slot["department_id"], "start": start,
            "end": logic.parse_ts(slot["end"])}


def _claim(s: Session, a: Appointment, slot: dict) -> None:
    s.add(SlotClaim(doctor_id=slot["doctor_id"], slot_start=slot["start"], slot_id=slot["slot_id"],
                    appointment_id=a.appointment_id))
    try:
        s.flush()
    except IntegrityError:
        s.rollback()
        raise ConflictError("slot already taken", {"rule": "slot_taken"})


def _overlap_check(s: Session, patient_id: str, start: datetime, exclude: str | None = None) -> None:
    q = select(Appointment.appointment_id).where(Appointment.patient_id == patient_id,
                                                 Appointment.slot_start == start, Appointment.status == "booked")
    if exclude:
        q = q.where(Appointment.appointment_id != exclude)
    if s.scalars(q).first():
        raise ConflictError("patient already has an appointment at this time", {"rule": "patient_overlap"})


def _book(s: Session, user: User, patient_id: str, slot: dict, reason: str | None, channel: str) -> Appointment:
    """Guards 4-6 of 05 4.1: overlap, appointment + slot_claim in one transaction, outbox event, audit."""
    _overlap_check(s, patient_id, slot["start"])
    a = Appointment(patient_id=patient_id, doctor_id=slot["doctor_id"], department_id=slot["department_id"],
                    department_code=slot["department_code"], slot_id=slot["slot_id"], slot_start=slot["start"],
                    slot_end=slot["end"], kind="scheduled", status="booked", channel=channel, reason=reason,
                    created_by_sub=user.sub)
    s.add(a)
    try:
        s.flush()
    except IntegrityError:
        s.rollback()
        raise ConflictError("patient already has an appointment at this time", {"rule": "patient_overlap"})
    _claim(s, a, slot)
    add_event(s, "AppointmentBooked", _event_data(a, department_code=a.department_code, channel=channel,
                                                  **_slot_fields(a)), patient_id=patient_id)
    return a


def _offer_slot(s: Session, department_id: str, doctor_id: str, slot_id: str, slot_start: datetime | None,
                now: datetime) -> WaitingEntry | None:
    """Offer a freed slot to the oldest matching waiting entry (05 3.3); no event, carried in the caller's event."""
    if slot_start is None:
        return None
    rows = s.scalars(select(WaitingEntry).where(WaitingEntry.department_id == department_id,
                                                WaitingEntry.status == "waiting")
                     .order_by(WaitingEntry.created_at, WaitingEntry.waiting_id)).all()
    for w in rows:
        if logic.entry_matches_slot(w, department_id, doctor_id, slot_start, now):
            w.status, w.offered_slot_id, w.offered_slot_start = "offered", slot_id, slot_start
            w.offered_doctor_id, w.offered_at = doctor_id, now
            w.offer_expires_at = now + timedelta(minutes=logic.waitlist_offer_min())
            w.offers_made += 1
            return w
    return None


def _offer_data(w: WaitingEntry | None) -> dict | None:
    if w is None:
        return None
    return {"entry_id": w.waiting_id, "patient_id": w.patient_id, "slot_start": ts(w.offered_slot_start),
            "doctor_id": w.offered_doctor_id}


def _release_claim(s: Session, a: Appointment) -> None:
    c = s.get(SlotClaim, (a.doctor_id, a.slot_start))
    if c is not None:
        s.delete(c)
        s.flush()


def _replay(hit) -> JSONResponse:
    return JSONResponse(hit[1], status_code=hit[0], headers={"Idempotent-Replay": "true"})


def _naive_utc(dt: datetime) -> datetime:
    return dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo else dt


def _body_dict(b) -> dict:
    return b.model_dump(mode="json")


# ---------------------------------------------------------------- ap1 slot search
@router.get("/v1/appointments/slots")
def search_slots(department_id: str | None = None, doctor_id: str | None = None, date: str | None = None,
                 from_: str | None = Query(None, alias="from"), to: str | None = None,
                 limit: int = Query(20, ge=1, le=50),
                 user: User = Depends(auth.require_role("patient", "receptionist", "doctor", "nurse",
                                                        "billing_officer", "administrator"))):
    if not (department_id or doctor_id):
        raise ValidationAppError("department_id or doctor_id is required",
                                 [{"field": "department_id", "issue": "one of department_id/doctor_id required"}])
    params: dict = {"status": "free", "page_size": 200}
    if department_id:
        params["department_id"] = department_id
    if doctor_id:
        params["doctor_id"] = doctor_id
    if date:
        params["date"] = date
    elif from_ and to:
        try:
            span = (datetime.fromisoformat(to) - datetime.fromisoformat(from_)).days
        except ValueError:
            raise ValidationAppError("bad date range", [{"field": "from", "issue": "invalid date"}])
        if span < 0 or span > 14:
            raise ValidationAppError("range must be 0..14 days", [{"field": "to", "issue": "range too long"}])
        params["from"], params["to"] = from_, to
    else:
        raise ValidationAppError("date (or from and to) is required",
                                 [{"field": "date", "issue": "required"}])
    data = clients.get_doctor_client().list_slots(params)
    now = utcnow()
    items = []
    for x in data.get("items", []):
        if x.get("status") != "free" or logic.parse_ts(x["start"]) < now + timedelta(minutes=logic.slot_min_lead_min()):
            continue
        items.append({k: x.get(k) for k in ("slot_id", "doctor_id", "doctor_name", "department_id",
                                            "department_name", "start", "end")})
    items.sort(key=lambda i: i["start"])
    return {"items": items[:limit], "total": len(items)}


# ---------------------------------------------------------------- ap2 book
@router.post("/v1/appointments", status_code=201)
def book(body: BookIn, request: Request, s: Session = Depends(get_session),
         user: User = Depends(auth.require_permission("appt:W"))):
    key = require_idempotency_key(request)
    auth.patient_scope(user, body.patient_id)
    route = "/v1/appointments"
    hit = idem_lookup(s, key, user.sub, "POST", route, _body_dict(body))
    if hit:
        return _replay(hit)
    now = utcnow()
    slot = _fetch_slot(body.slot_id, now)
    channel = logic.derive_channel(user.role, user.via_agent)
    a = _book(s, user, body.patient_id, slot, body.reason, channel)
    _audit(s, request, user, "write", "appointment", a.appointment_id, a.patient_id)
    out = appointment_out(a)
    idem_store(s, key, user.sub, "POST", route, _body_dict(body), 201, out)
    s.commit()
    metrics.record_booking(channel, a.department_code or a.department_id)
    log.info("appointment.booked", operation="book", status=201, channel=channel)
    return JSONResponse(out, status_code=201)


# ---------------------------------------------------------------- ap3 list
@router.get("/v1/appointments")
def list_appointments(request: Request, patient_id: str | None = None, doctor_id: str | None = None,
                      department_id: str | None = None, date: date | None = None, status: str | None = None,
                      page: PageParams = Depends(), s: Session = Depends(get_session),
                      user: User = Depends(auth.require_permission("appt:R"))):
    if user.role == "patient":
        if not user.patient_id:
            raise auth.ForbiddenError("access denied")
        if patient_id and patient_id != user.patient_id:
            auth.patient_scope(user, patient_id)
        patient_id = user.patient_id
    q = select(Appointment)
    if patient_id:
        q = q.where(Appointment.patient_id == patient_id)
    if doctor_id:
        q = q.where(Appointment.doctor_id == doctor_id)
    if department_id:
        q = q.where(Appointment.department_id == department_id)
    if status:
        q = q.where(Appointment.status == status)
    if date:
        lo, hi = logic.day_bounds_utc(date)
        q = q.where(Appointment.slot_start >= lo, Appointment.slot_start < hi)
    q = q.order_by(Appointment.slot_start.desc(), Appointment.appointment_id)
    out = paginate(s, q, page, appointment_out)
    _audit(s, request, user, "read", "appointment", None, patient_id)
    s.commit()
    return out


# ---------------------------------------------------------------- ap14 waiting times (fixed path before {id})
@router.get("/v1/appointments/waiting-times")
def waiting_times(from_: datetime | None = Query(None, alias="from"), to: datetime | None = None,
                  department_id: str | None = None, s: Session = Depends(get_session),
                  user: User = Depends(auth.require_scope("ops:read", roles=("administrator",)))):
    now = utcnow()
    to_n = _naive_utc(to) if to else now
    from_n = _naive_utc(from_) if from_ else to_n - timedelta(hours=24)
    q = select(Appointment).where(Appointment.status.in_(["checked_in", "in_consultation", "completed", "no_show",
                                                          "booked"]))
    if department_id:
        q = q.where(Appointment.department_id == department_id)
    rows = [a for a in s.scalars(q).all()
            if (a.checked_in_at and from_n <= a.checked_in_at <= to_n)
            or (a.slot_start and from_n <= a.slot_start <= to_n)]

    def stats(items: list[Appointment]) -> dict:
        waits, waiting_now, checked, booked, noshow = [], 0, 0, 0, 0
        for a in items:
            if a.checked_in_at:
                checked += 1
                if a.consultation_started_at:
                    waits.append(max(0.0, (a.consultation_started_at - a.checked_in_at).total_seconds() / 60))
                elif a.status == "checked_in":
                    waiting_now += 1
                    waits.append(max(0.0, (now - a.checked_in_at).total_seconds() / 60))
            if a.kind == "scheduled" and a.status != "cancelled":
                booked += 1
            if a.status == "no_show":
                noshow += 1
        p90 = logic.percentile(waits, 90)
        denom = noshow + checked
        return {"checked_in": checked, "avg_wait_min": round(sum(waits) / len(waits), 1) if waits else 0,
                "p90_wait_min": round(p90, 1) if p90 is not None else 0, "waiting_now": waiting_now,
                "no_show_count": noshow, "booked_count": booked,
                "no_show_rate": round(noshow / denom, 4) if denom else 0}

    depts: dict[str, list[Appointment]] = {}
    for a in rows:
        depts.setdefault(a.department_id, []).append(a)
    departments = [{"department_id": d, **stats(v)} for d, v in sorted(depts.items())]
    # no-show risk: basis_rate over the last 30 days x next-day bookings
    today = logic.local_date(now)
    lo, hi = logic.day_bounds_utc(today + timedelta(days=1))
    ago = now - timedelta(days=30)
    risk = []
    all_dept = {a.department_id for a in s.scalars(select(Appointment)).all()}
    for d in sorted(all_dept):
        if department_id and d != department_id:
            continue
        hist = s.scalars(select(Appointment).where(Appointment.department_id == d, Appointment.slot_end >= ago,
                                                   Appointment.slot_end <= now)).all()
        ns = sum(1 for a in hist if a.status == "no_show")
        den = sum(1 for a in hist if a.status in ("no_show", "completed", "checked_in", "in_consultation"))
        rate = round(ns / den, 4) if den else 0
        nxt = s.scalar(select(func.count()).select_from(Appointment).where(
            Appointment.department_id == d, Appointment.status == "booked", Appointment.slot_start >= lo,
            Appointment.slot_start < hi)) or 0
        risk.append({"department_id": d, "next_day_booked": nxt, "expected_no_shows": round(rate * nxt, 2),
                     "basis_rate": rate})
    return {"window": {"from": ts(from_n), "to": ts(to_n)}, "overall": stats(rows), "departments": departments,
            "no_show_risk": risk}


# ---------------------------------------------------------------- ap8 walk-in (fixed path before {id})
@router.post("/v1/appointments/walk-in", status_code=201)
def walk_in(body: WalkInIn, request: Request, s: Session = Depends(get_session),
            user: User = Depends(auth.require_role("receptionist"))):
    doc = clients.get_doctor_client().get_doctor(body.doctor_id)
    if doc.get("department_id") != body.department_id:
        raise RuleViolationError("doctor does not belong to the department", {"rule": "department_mismatch"})
    now = utcnow()
    a = Appointment(patient_id=body.patient_id, doctor_id=body.doctor_id, department_id=body.department_id,
                    department_code=doc.get("department_code") or body.department_id, kind="walk_in",
                    status="checked_in", channel=logic.derive_channel(user.role, user.via_agent),
                    reason=body.reason, checked_in_at=now, created_by_sub=user.sub)
    s.add(a)
    s.flush()
    add_event(s, "PatientCheckedIn", _event_data(a, checked_in_at=ts(now), walk_in=True), patient_id=a.patient_id)
    _audit(s, request, user, "write", "appointment", a.appointment_id, a.patient_id)
    s.commit()
    return JSONResponse(appointment_out(a), status_code=201)


# ---------------------------------------------------------------- ap4 get
@router.get("/v1/appointments/{appointment_id}")
def get_appointment(appointment_id: str, request: Request, s: Session = Depends(get_session),
                    user: User = Depends(auth.require_permission("appt:R"))):
    a = _get_appt(s, appointment_id, user)
    _audit(s, request, user, "read", "appointment", a.appointment_id, a.patient_id)
    s.commit()
    return appointment_out(a)


# ---------------------------------------------------------------- ap5 reschedule
@router.put("/v1/appointments/{appointment_id}")
def reschedule(appointment_id: str, body: RescheduleIn, request: Request, s: Session = Depends(get_session),
               user: User = Depends(auth.require_permission("appt:W"))):
    key = require_idempotency_key(request, required=False)
    a = _get_appt(s, appointment_id, user)
    route = f"/v1/appointments/{appointment_id}"
    hit = idem_lookup(s, key, user.sub, "PUT", route, _body_dict(body))
    if hit:
        return _replay(hit)
    if a.status != "booked":
        raise InvalidStateError("only a booked appointment can be rescheduled")
    if body.version is not None and body.version != a.version:
        raise ConflictError("appointment was modified", {"rule": "version_mismatch"})
    now = utcnow()
    if body.slot_id == a.slot_id:
        raise RuleViolationError("new slot equals the current slot", {"rule": "same_slot"})
    if a.reschedule_count >= logic.reschedule_max():
        raise RuleViolationError("reschedule limit reached", {"rule": "reschedule_limit"})
    if a.slot_start and now >= a.slot_start:
        raise RuleViolationError("appointment already started", {"rule": "reschedule_too_late"})
    slot = _fetch_slot(body.slot_id, now)
    if slot["department_id"] != a.department_id:
        raise RuleViolationError("new slot must be in the same department", {"rule": "department_mismatch"})
    _overlap_check(s, a.patient_id, slot["start"], exclude=a.appointment_id)
    old_id, old_start, old_doctor = a.slot_id, a.slot_start, a.doctor_id
    _release_claim(s, a)
    a.slot_id, a.doctor_id, a.slot_start, a.slot_end = slot["slot_id"], slot["doctor_id"], slot["start"], slot["end"]
    a.version += 1
    a.reschedule_count += 1
    try:
        s.flush()
    except IntegrityError:
        s.rollback()
        raise ConflictError("patient already has an appointment at this time", {"rule": "patient_overlap"})
    _claim(s, a, slot)
    offer = _offer_slot(s, a.department_id, old_doctor, old_id, old_start, now)
    add_event(s, "AppointmentRescheduled",
              _event_data(a, previous_slot_id=old_id, previous_slot_start=ts(old_start), channel=a.channel,
                          waitlist_offer=_offer_data(offer), **_slot_fields(a)), patient_id=a.patient_id)
    _audit(s, request, user, "write", "appointment", a.appointment_id, a.patient_id)
    out = appointment_out(a)
    idem_store(s, key, user.sub, "PUT", route, _body_dict(body), 200, out)
    s.commit()
    return out


# ---------------------------------------------------------------- ap6 cancel
@router.post("/v1/appointments/{appointment_id}/cancel")
def cancel(appointment_id: str, request: Request, body: CancelIn | None = None, s: Session = Depends(get_session),
           user: User = Depends(auth.require_permission("appt:W"))):
    a = _get_appt(s, appointment_id, user)
    if a.status != "booked":
        raise InvalidStateError("only a booked appointment can be cancelled")
    now = utcnow()
    if a.slot_start and now >= a.slot_start:
        raise RuleViolationError("appointment already started", {"rule": "cancel_too_late"})
    _release_claim(s, a)
    a.status, a.cancelled_at, a.version = "cancelled", now, a.version + 1
    a.cancel_reason = body.reason if body else None
    a.cancel_reason_code = logic.cancel_reason_code(user.role)
    a.cancelled_by_role = logic.cancelled_by(user.role)
    offer = _offer_slot(s, a.department_id, a.doctor_id, a.slot_id, a.slot_start, now)
    add_event(s, "AppointmentCancelled",
              _event_data(a, cancelled_by_role=a.cancelled_by_role, reason_code=a.cancel_reason_code,
                          waitlist_offer=_offer_data(offer), **_slot_fields(a)), patient_id=a.patient_id)
    _audit(s, request, user, "write", "appointment", a.appointment_id, a.patient_id)
    s.commit()
    out = appointment_out(a)
    out["waitlist_offer"] = waiting_out(offer) if offer else None
    return out


# ---------------------------------------------------------------- ap7 check-in
@router.post("/v1/appointments/{appointment_id}/checkin")
def check_in(appointment_id: str, request: Request, s: Session = Depends(get_session),
             user: User = Depends(auth.require_role("receptionist"))):
    a = _get_appt(s, appointment_id)
    if a.status != "booked":
        raise InvalidStateError("only a booked appointment can be checked in")
    now = utcnow()
    if a.slot_start is None or logic.local_date(a.slot_start) != logic.local_date(now):
        raise RuleViolationError("appointment is not today", {"rule": "not_today"})
    a.status, a.checked_in_at, a.version = "checked_in", now, a.version + 1
    add_event(s, "PatientCheckedIn", _event_data(a, checked_in_at=ts(now), walk_in=False), patient_id=a.patient_id)
    _audit(s, request, user, "write", "appointment", a.appointment_id, a.patient_id)
    s.commit()
    return appointment_out(a)


# ---------------------------------------------------------------- ap9 / ap10 progress
@router.post("/v1/appointments/{appointment_id}/start")
def start(appointment_id: str, request: Request, s: Session = Depends(get_session),
          user: User = Depends(auth.require_permission("appt:progress"))):
    a = _get_appt(s, appointment_id)
    if a.status != "checked_in":
        raise InvalidStateError("only a checked-in appointment can be started")
    now = utcnow()
    a.status, a.consultation_started_at, a.version = "in_consultation", now, a.version + 1
    _audit(s, request, user, "write", "appointment", a.appointment_id, a.patient_id)
    s.commit()
    wait_ms = max(0.0, (now - a.checked_in_at).total_seconds() * 1000) if a.checked_in_at else 0.0
    metrics.record_opd_wait(a.department_code or a.department_id, wait_ms)
    return appointment_out(a)


@router.post("/v1/appointments/{appointment_id}/complete")
def complete(appointment_id: str, request: Request, s: Session = Depends(get_session),
             user: User = Depends(auth.require_role("doctor"))):
    a = _get_appt(s, appointment_id)
    if a.status != "in_consultation":
        raise InvalidStateError("only an appointment in consultation can be completed")
    a.status, a.completed_at, a.version = "completed", utcnow(), a.version + 1
    _audit(s, request, user, "write", "appointment", a.appointment_id, a.patient_id)
    s.commit()
    return appointment_out(a)


# ---------------------------------------------------------------- waiting list
@router.post("/v1/waiting-list", status_code=201)
def join_waiting(body: WaitingIn, request: Request, s: Session = Depends(get_session),
                 user: User = Depends(auth.require_permission("appt:W"))):
    auth.patient_scope(user, body.patient_id)
    if body.to_date < body.from_date or (body.to_date - body.from_date).days > 30:
        raise RuleViolationError("date window must be 0..30 days", {"rule": "window"})
    dup = s.scalars(select(WaitingEntry.waiting_id).where(
        WaitingEntry.patient_id == body.patient_id, WaitingEntry.department_id == body.department_id,
        WaitingEntry.status.in_(["waiting", "offered"]))).first()
    if dup:
        raise ConflictError("patient already waiting in this department", {"rule": "already_waiting"})
    w = WaitingEntry(patient_id=body.patient_id, department_id=body.department_id, doctor_id=body.doctor_id,
                     earliest_date=body.from_date, latest_date=body.to_date)
    s.add(w)
    s.flush()
    _audit(s, request, user, "write", "waiting_entry", w.waiting_id, w.patient_id)
    s.commit()
    return JSONResponse(waiting_out(w), status_code=201)


@router.get("/v1/waiting-list")
def list_waiting(request: Request, patient_id: str | None = None, department_id: str | None = None,
                 status: str | None = None, page: PageParams = Depends(), s: Session = Depends(get_session),
                 user: User = Depends(auth.require_role("patient", "receptionist", "administrator"))):
    if user.role == "patient":
        if patient_id:
            auth.patient_scope(user, patient_id)
        patient_id = user.patient_id
        if not patient_id:
            raise auth.ForbiddenError("access denied")
    q = select(WaitingEntry)
    if patient_id:
        q = q.where(WaitingEntry.patient_id == patient_id)
    if department_id:
        q = q.where(WaitingEntry.department_id == department_id)
    if status:
        q = q.where(WaitingEntry.status == status)
    out = paginate(s, q.order_by(WaitingEntry.created_at, WaitingEntry.waiting_id), page, waiting_out)
    _audit(s, request, user, "read", "waiting_entry", None, patient_id)
    s.commit()
    return out


def _get_entry(s: Session, waiting_id: str, user: User) -> WaitingEntry:
    w = s.get(WaitingEntry, waiting_id)
    if w is None:
        raise NotFoundError("waiting entry not found")
    auth.patient_scope(user, w.patient_id)
    return w


@router.delete("/v1/waiting-list/{waiting_id}", status_code=204)
def remove_waiting(waiting_id: str, request: Request, s: Session = Depends(get_session),
                   user: User = Depends(auth.require_permission("appt:W"))):
    w = _get_entry(s, waiting_id, user)
    if w.status not in ("waiting", "offered"):
        raise InvalidStateError("entry can no longer be removed")
    w.status = "removed"
    _audit(s, request, user, "write", "waiting_entry", w.waiting_id, w.patient_id)
    s.commit()
    return Response(status_code=204)


@router.post("/v1/waiting-list/{waiting_id}/accept", status_code=201)
def accept_offer(waiting_id: str, request: Request, s: Session = Depends(get_session),
                 user: User = Depends(auth.require_permission("appt:W"))):
    w = _get_entry(s, waiting_id, user)
    if w.status != "offered":
        raise InvalidStateError("entry has no open offer")
    now = utcnow()
    if w.offer_expires_at and now > w.offer_expires_at:
        raise SlotNotAvailableError("offer expired")
    slot = _fetch_slot(w.offered_slot_id, now, offered=True)
    try:
        a = _book(s, user, w.patient_id, slot, None, logic.derive_channel(user.role, user.via_agent))
    except ConflictError:  # slot taken meanwhile: entry goes back to waiting (05 3.3), then 409
        w2 = s.get(WaitingEntry, waiting_id)
        w2.status, w2.offered_slot_id, w2.offered_slot_start = "waiting", None, None
        w2.offer_expires_at = None
        s.commit()
        raise
    w.status = "booked"
    _audit(s, request, user, "write", "appointment", a.appointment_id, a.patient_id)
    s.commit()
    metrics.record_booking(a.channel, a.department_code or a.department_id)
    return JSONResponse(appointment_out(a), status_code=201)


@router.post("/v1/waiting-list/{waiting_id}/decline")
def decline_offer(waiting_id: str, request: Request, s: Session = Depends(get_session),
                  user: User = Depends(auth.require_permission("appt:W"))):
    w = _get_entry(s, waiting_id, user)
    if w.status != "offered":
        raise InvalidStateError("entry has no open offer")
    slot_id, slot_start, doctor_id = w.offered_slot_id, w.offered_slot_start, w.offered_doctor_id
    w.status = "declined"
    s.flush()
    _offer_slot(s, w.department_id, doctor_id, slot_id, slot_start, utcnow())
    _audit(s, request, user, "write", "waiting_entry", w.waiting_id, w.patient_id)
    s.commit()
    return waiting_out(w)
