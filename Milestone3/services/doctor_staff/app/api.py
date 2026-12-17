"""Doctor and staff endpoints ds1-ds17 (02 section 3)."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from common import auth, config
from common import logging as shlog
from common.audit import write_audit
from common.db import get_session, utcnow
from common.errors import (
    ConflictError,
    InvalidStateError,
    NotFoundError,
    RuleViolationError,
    SlotNotAvailableError,
    ValidationAppError,
)
from common.ids import new_id
from common.pagination import PageParams, paginate

from . import logic
from .models import Department, Doctor, DoctorAvailability, Slot
from .schemas import (
    AvailabilityIn,
    BlockIn,
    DepartmentCreate,
    DepartmentUpdate,
    DoctorCreate,
    DoctorUpdate,
    GenerateIn,
    SlotCreate,
)

router = APIRouter()
log = shlog.get_logger("doctor_staff")
CATALOG = auth.require_permission("catalog:R")
ADMIN = auth.require_permission("admin:manage")


def _audit(session: Session, request: Request, user: auth.User, action: str, rtype: str, rid: str | None) -> None:
    write_audit(session, user, action, (rtype, rid), purpose=request.headers.get("x-purpose") or "scheduling",
                source_ip=request.client.host if request.client else None)


def dept_out(d: Department) -> dict:
    return {"department_id": d.department_id, "name": d.name, "description": d.description, "active": bool(d.active),
            "code": d.code}


def doctor_out(d: Doctor, dept: Department | None, contact: bool) -> dict:
    return {"doctor_id": d.doctor_id, "user_sub": d.user_sub, "full_name": d.full_name,
            "department_id": d.department_id, "department_name": dept.name if dept else None,
            "specialty": d.specialty, "slot_minutes": d.slot_minutes, "email": d.email if contact else None,
            "phone": d.phone if contact else None, "active": bool(d.active)}


def slot_out(s: Slot, d: Doctor, dept: Department | None) -> dict:
    return {"slot_id": s.slot_id, "doctor_id": s.doctor_id, "doctor_name": d.full_name,
            "department_id": d.department_id, "department_name": dept.name if dept else None,
            "start": logic.iso(s.start_at), "end": logic.iso(s.end_at), "status": s.status,
            "block_reason": s.block_reason}


def _doctor(session: Session, doctor_id: str) -> Doctor:
    d = session.get(Doctor, doctor_id)
    if not d:
        raise NotFoundError("doctor not found")
    return d


def _dept(session: Session, department_id: str) -> Department:
    d = session.get(Department, department_id)
    if not d:
        raise NotFoundError("department not found")
    return d


def _slot_view(session: Session, s: Slot) -> dict:
    d = session.get(Doctor, s.doctor_id)
    return slot_out(s, d, session.get(Department, d.department_id))


def _utc(dt: datetime) -> datetime:
    return dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo else dt


def _windows(session: Session, doctor_id: str) -> list[dict]:
    rows = session.scalars(select(DoctorAvailability).where(DoctorAvailability.doctor_id == doctor_id)
                           .order_by(DoctorAvailability.weekday, DoctorAvailability.start_local)).all()
    return [{"weekday": r.weekday, "start": r.start_local, "end": r.end_local} for r in rows]


# ---- departments -----------------------------------------------------------
@router.get("/v1/departments")
def list_departments(params: PageParams = Depends(), active: bool = True, session: Session = Depends(get_session),
                     user: auth.User = Depends(CATALOG)):
    stmt = select(Department).where(Department.active == active).order_by(Department.name, Department.department_id)
    return paginate(session, stmt, params, dept_out)


@router.post("/v1/departments", status_code=201)
def create_department(body: DepartmentCreate, request: Request, session: Session = Depends(get_session),
                      user: auth.User = Depends(ADMIN)):
    if session.scalars(select(Department).where(Department.name == body.name)).first():
        raise ConflictError("department name exists")
    taken = set(session.scalars(select(Department.code)).all())
    d = Department(department_id=new_id("DEP"), code=logic.make_code(body.name, taken), name=body.name,
                   description=body.description, active=True, created_at=utcnow())
    session.add(d)
    _audit(session, request, user, "write", "department", d.department_id)
    session.commit()
    return dept_out(d)


@router.put("/v1/departments/{department_id}")
def update_department(department_id: str, body: DepartmentUpdate, request: Request,
                      session: Session = Depends(get_session), user: auth.User = Depends(ADMIN)):
    d = _dept(session, department_id)
    if body.name is not None and body.name != d.name:
        if session.scalars(select(Department).where(Department.name == body.name)).first():
            raise ConflictError("department name exists")
        d.name = body.name
    if "description" in body.model_fields_set:
        d.description = body.description
    if body.active is not None:
        d.active = body.active
    _audit(session, request, user, "write", "department", d.department_id)
    session.commit()
    return dept_out(d)


# ---- doctors ---------------------------------------------------------------
@router.get("/v1/doctors")
def list_doctors(params: PageParams = Depends(), department_id: str | None = None, q: str | None = None,
                 active: bool = True, session: Session = Depends(get_session), user: auth.User = Depends(CATALOG)):
    stmt = select(Doctor).where(Doctor.active == active)
    if department_id:
        stmt = stmt.where(Doctor.department_id == department_id)
    if q:
        stmt = stmt.where(Doctor.full_name.ilike(f"%{q.strip()}%"))
    stmt = stmt.order_by(Doctor.full_name, Doctor.doctor_id)
    contact = user.role in ("administrator", "receptionist")
    depts = {d.department_id: d for d in session.scalars(select(Department)).all()}
    return paginate(session, stmt, params, lambda d: doctor_out(d, depts.get(d.department_id), contact))


@router.get("/v1/doctors/{doctor_id}")
def get_doctor(doctor_id: str, session: Session = Depends(get_session), user: auth.User = Depends(CATALOG)):
    d = _doctor(session, doctor_id)
    return doctor_out(d, session.get(Department, d.department_id), user.role in ("administrator", "receptionist"))


@router.post("/v1/doctors", status_code=201)
def create_doctor(body: DoctorCreate, request: Request, session: Session = Depends(get_session),
                  user: auth.User = Depends(ADMIN)):
    dept = _dept(session, body.department_id)
    if body.user_sub and session.scalars(select(Doctor).where(Doctor.user_sub == body.user_sub)).first():
        raise ConflictError("user already bound to a doctor")
    now = utcnow()
    d = Doctor(doctor_id=new_id("D"), user_sub=body.user_sub, full_name=body.full_name,
               department_id=body.department_id, specialty=body.specialty, slot_minutes=body.slot_minutes,
               email=body.email, phone=body.phone, active=True, created_at=now, updated_at=now)
    session.add(d)
    _audit(session, request, user, "write", "doctor", d.doctor_id)
    session.commit()
    return doctor_out(d, dept, True)


@router.get("/v1/doctors/{doctor_id}/contact")
def doctor_contact(doctor_id: str, request: Request, session: Session = Depends(get_session),
                   user: auth.User = Depends(auth.require_scope("staff:contact:read", roles=("administrator",)))):
    d = _doctor(session, doctor_id)
    _audit(session, request, user, "read", "doctor_contact", doctor_id)
    session.commit()
    return {"doctor_id": d.doctor_id, "full_name": d.full_name, "email": d.email, "phone": d.phone}


@router.put("/v1/doctors/{doctor_id}")
def update_doctor(doctor_id: str, body: DoctorUpdate, request: Request, session: Session = Depends(get_session),
                  user: auth.User = Depends(ADMIN)):
    d = _doctor(session, doctor_id)
    data = body.model_dump(exclude_unset=True)
    if "department_id" in data:
        if data["department_id"] is None:
            raise ValidationAppError("department_id cannot be null", [{"field": "department_id", "issue": "null"}])
        _dept(session, data["department_id"])
    if data.get("user_sub") and data["user_sub"] != d.user_sub and session.scalars(
            select(Doctor).where(Doctor.user_sub == data["user_sub"])).first():
        raise ConflictError("user already bound to a doctor")
    for k, v in data.items():
        if v is None and k in ("full_name", "specialty", "slot_minutes", "active"):
            raise ValidationAppError("field cannot be null", [{"field": k, "issue": "null"}])
        setattr(d, k, v)
    d.updated_at = utcnow()
    _audit(session, request, user, "write", "doctor", doctor_id)
    session.commit()
    return doctor_out(d, session.get(Department, d.department_id), True)


# ---- availability ----------------------------------------------------------
@router.get("/v1/doctors/{doctor_id}/availability")
def get_availability(doctor_id: str, session: Session = Depends(get_session), user: auth.User = Depends(CATALOG)):
    _doctor(session, doctor_id)
    return {"doctor_id": doctor_id, "windows": _windows(session, doctor_id)}


@router.put("/v1/doctors/{doctor_id}/availability")
def put_availability(doctor_id: str, body: AvailabilityIn, request: Request, session: Session = Depends(get_session),
                     user: auth.User = Depends(ADMIN)):
    _doctor(session, doctor_id)
    wins = [w.model_dump() for w in body.windows]
    err = logic.validate_windows(wins)
    if err:
        raise RuleViolationError(err)
    replace_availability(session, doctor_id, wins)
    _audit(session, request, user, "write", "availability", doctor_id)
    session.commit()
    log.info("availability.updated", user_role=user.role, status=200)
    return {"doctor_id": doctor_id, "windows": _windows(session, doctor_id)}


def replace_availability(session: Session, doctor_id: str, wins: list[dict]) -> None:
    for r in session.scalars(select(DoctorAvailability).where(DoctorAvailability.doctor_id == doctor_id)).all():
        session.delete(r)
    session.flush()
    for w in wins:
        session.add(DoctorAvailability(doctor_id=doctor_id, weekday=w["weekday"], start_local=w["start"],
                                       end_local=w["end"]))
    session.flush()


# ---- slots -----------------------------------------------------------------
def generate_slots(session: Session, doctor_ids: list[str] | None, d_from: date, d_to: date,
                   now: datetime | None = None) -> tuple[int, int]:
    """Idempotent generation from weekly availability; returns (created, skipped). Caller commits."""
    now = now or logic.now_utc()
    docs = ([_doctor(session, i) for i in doctor_ids] if doctor_ids
            else list(session.scalars(select(Doctor).where(Doctor.active == True).order_by(Doctor.doctor_id)).all()))  # noqa: E712
    created = skipped = 0
    for doc in docs:
        wins = _windows(session, doc.doctor_id)
        lo, hi = logic.day_range_utc(d_from, d_to)
        existing = {r for r in session.scalars(select(Slot.start_at).where(
            Slot.doctor_id == doc.doctor_id, Slot.start_at >= lo - timedelta(days=1), Slot.start_at < hi
            + timedelta(days=1))).all()}
        d = d_from
        while d <= d_to:
            for start, end in logic.generate_for_date(d, wins, doc.slot_minutes):
                if start <= now or start in existing:
                    skipped += 1
                    continue
                session.add(Slot(slot_id=new_id("SL"), doctor_id=doc.doctor_id, start_at=start, end_at=end,
                                 status="free", created_at=utcnow(), updated_at=utcnow()))
                existing.add(start)
                created += 1
            d += timedelta(days=1)
    session.flush()
    return created, skipped


@router.post("/v1/slots/generate")
def generate(body: GenerateIn, request: Request, session: Session = Depends(get_session),
             user: auth.User = Depends(ADMIN)):
    if body.to < body.from_ or (body.to - body.from_).days + 1 > 31:
        raise RuleViolationError("date range must be 1..31 days")
    if body.doctor_id:
        _doctor(session, body.doctor_id)
    created, skipped = generate_slots(session, [body.doctor_id] if body.doctor_id else None, body.from_, body.to)
    _audit(session, request, user, "write", "slot", None)
    session.commit()
    log.info("slot.created", user_role=user.role, status=200, count=created)
    return {"created": created, "skipped": skipped}


@router.post("/v1/slots", status_code=201)
def create_slot(body: SlotCreate, request: Request, session: Session = Depends(get_session),
                user: auth.User = Depends(ADMIN)):
    _doctor(session, body.doctor_id)
    start, end = _utc(body.start), _utc(body.end)
    if end <= start:
        raise RuleViolationError("end must be after start")
    if start <= logic.now_utc():
        raise RuleViolationError("slot must be in the future")
    clash = session.scalars(select(Slot).where(Slot.doctor_id == body.doctor_id, Slot.start_at < end,
                                               Slot.end_at > start)).first()
    if clash:
        raise ConflictError("slot overlaps an existing slot")
    s = Slot(slot_id=new_id("SL"), doctor_id=body.doctor_id, start_at=start, end_at=end, status="free",
             created_at=utcnow(), updated_at=utcnow())
    session.add(s)
    _audit(session, request, user, "write", "slot", s.slot_id)
    session.commit()
    log.info("slot.created", user_role=user.role, status=201)
    return _slot_view(session, s)


class SlotPage:
    def __init__(self, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=200)):
        self.page, self.page_size = page, page_size


def _range(date_: date | None, from_: date | None, to: date | None):
    if date_:
        return logic.day_range_utc(date_)
    if from_ or to:
        return logic.day_range_utc(from_ or to, to or from_)
    return None


def _slot_query(doctor_id: str | None, department_id: str | None, rng, status: str):
    stmt = select(Slot)
    if doctor_id:
        stmt = stmt.where(Slot.doctor_id == doctor_id)
    if department_id:
        stmt = stmt.where(Slot.doctor_id.in_(select(Doctor.doctor_id).where(Doctor.department_id == department_id)))
    if rng:
        stmt = stmt.where(Slot.start_at >= rng[0], Slot.start_at < rng[1])
    if status not in ("free", "booked", "blocked"):
        raise ValidationAppError("invalid status", [{"field": "status", "issue": "free|booked|blocked"}])
    stmt = stmt.where(Slot.status == status)
    if status == "free":
        lead = config.get_int("SLOT_MIN_LEAD_MIN", 15)
        stmt = stmt.where(Slot.start_at >= logic.now_utc() + timedelta(minutes=lead))
    return stmt.order_by(Slot.start_at, Slot.slot_id)


def _slot_page(session: Session, stmt, params: SlotPage) -> dict:
    docs = {d.doctor_id: d for d in session.scalars(select(Doctor)).all()}
    depts = {d.department_id: d for d in session.scalars(select(Department)).all()}
    return paginate(session, stmt, params, lambda s: slot_out(s, docs[s.doctor_id], depts.get(docs[s.doctor_id].department_id)))


@router.get("/v1/slots")
def search_slots(params: SlotPage = Depends(), department_id: str | None = None, doctor_id: str | None = None,
                 date: date | None = None, from_: date | None = Query(None, alias="from"), to: date | None = None,
                 status: str = "free", session: Session = Depends(get_session), user: auth.User = Depends(CATALOG)):
    if not (department_id or doctor_id):
        raise ValidationAppError("department_id or doctor_id is required",
                                 [{"field": "department_id", "issue": "department_id or doctor_id required"}])
    rng = _range(date, from_, to)
    if rng is None:
        raise ValidationAppError("a date filter is required", [{"field": "date", "issue": "date or from/to required"}])
    if user.role == "patient":
        status = "free"
    return _slot_page(session, _slot_query(doctor_id, department_id, rng, status), params)


@router.get("/v1/slots/{slot_id}")
def get_slot(slot_id: str, session: Session = Depends(get_session), user: auth.User = Depends(CATALOG)):
    s = session.get(Slot, slot_id)
    if not s:
        raise NotFoundError("slot not found")
    return _slot_view(session, s)


@router.get("/v1/doctors/{doctor_id}/slots")
def doctor_slots(doctor_id: str, params: SlotPage = Depends(), date: date | None = None,
                 from_: date | None = Query(None, alias="from"), to: date | None = None, status: str = "free",
                 session: Session = Depends(get_session), user: auth.User = Depends(CATALOG)):
    _doctor(session, doctor_id)
    if user.role == "patient":
        status = "free"
    return _slot_page(session, _slot_query(doctor_id, None, _range(date, from_, to), status), params)


@router.post("/v1/slots/{slot_id}/block")
def block_slot(slot_id: str, body: BlockIn, request: Request, session: Session = Depends(get_session),
               user: auth.User = Depends(ADMIN)):
    s = session.get(Slot, slot_id)
    if not s:
        raise NotFoundError("slot not found")
    if s.status == "booked":
        raise SlotNotAvailableError("slot is booked")
    if s.status == "blocked":
        raise InvalidStateError("slot already blocked")
    s.status, s.block_reason, s.updated_at = "blocked", body.reason, utcnow()
    _audit(session, request, user, "write", "slot", slot_id)
    session.commit()
    log.info("slot.blocked", user_role=user.role, status=200)
    return _slot_view(session, s)


@router.post("/v1/slots/{slot_id}/unblock")
def unblock_slot(slot_id: str, request: Request, session: Session = Depends(get_session),
                 user: auth.User = Depends(ADMIN)):
    s = session.get(Slot, slot_id)
    if not s:
        raise NotFoundError("slot not found")
    if s.status != "blocked":
        raise InvalidStateError("slot is not blocked")
    s.status, s.block_reason, s.updated_at = "free", None, utcnow()
    _audit(session, request, user, "write", "slot", slot_id)
    session.commit()
    return _slot_view(session, s)
