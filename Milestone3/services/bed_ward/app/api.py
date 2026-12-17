"""bed_ward REST (02 section 9: bd1-bd12)."""
from __future__ import annotations

import threading
import time
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from common import auth, metrics
from common import logging as shlog
from common.audit import write_audit
from common.db import get_session, utcnow
from common.errors import (
    AppError,
    ConflictError,
    InvalidStateError,
    NotFoundError,
    ValidationAppError,
)
from common.events.outbox import add_event
from common.pagination import PageParams, paginate
from common.pseudonym import patient_ref
from services.bed_ward.app import logic
from services.bed_ward.app.models import Admission, Bed, BedTransfer, Ward
from services.bed_ward.app.schemas import (
    AdmissionIn,
    BedIn,
    BedUpdate,
    CancelIn,
    DischargeIn,
    TransferIn,
    WardIn,
)

router = APIRouter(tags=["bed-ward"])
PURPOSES = {"registration", "scheduling", "treatment", "diagnostics", "dispensing", "billing", "bed_management",
            "operations", "self_service", "security_admin"}
READ_ROLES = ("receptionist", "doctor", "nurse", "administrator")
rd = auth.require_permission("bed:R")
wr = auth.require_permission("bed:W")
ops = auth.require_scope("ops:read", roles=READ_ROLES)


def iso(d: datetime | None) -> str | None:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ") if d else None


def audit(session: Session, request: Request, user, action: str, rtype: str, rid: str | None = None,
          pid: str | None = None) -> None:
    p = request.headers.get("x-purpose") or "bed_management"
    if p not in PURPOSES:
        raise ValidationAppError("unknown purpose", [{"field": "X-Purpose", "issue": "unknown value"}])
    write_audit(session, user, action, (rtype, rid), purpose=p, patient_ref=patient_ref(pid))


def require_admin(user: auth.User) -> None:
    if user.role != "administrator":
        raise auth.ForbiddenError("access denied")


# ---- serializers -----------------------------------------------------------
def ward_out(session: Session, w: Ward) -> dict:
    n = session.scalar(select(func.count()).select_from(Bed).where(Bed.ward_id == w.ward_id)) or 0
    return {"ward_id": w.ward_id, "name": w.name, "ward_type": w.ward_type, "bed_count": n}


def bed_out(session: Session, b: Bed, user=None) -> dict:
    w = session.get(Ward, b.ward_id)
    out = {"bed_id": b.bed_id, "ward_id": b.ward_id, "ward_name": w.name, "ward_type": w.ward_type,
           "label": b.label, "status": b.status}
    if user is None or user.role != "receptionist":
        out["admission_id"] = session.scalar(select(Admission.admission_id).where(
            Admission.bed_id == b.bed_id, Admission.status == "admitted"))
    return out


def adm_out(session: Session, a: Admission) -> dict:
    w = session.get(Ward, a.ward_id)
    trs = session.scalars(select(BedTransfer).where(BedTransfer.admission_id == a.admission_id)
                          .order_by(BedTransfer.id)).all()
    return {"admission_id": a.admission_id, "patient_id": a.patient_id, "bed_id": a.bed_id, "ward_id": a.ward_id,
            "ward_type": w.ward_type if w else None, "encounter_id": a.encounter_id,
            "admitting_doctor_id": a.admitting_doctor_id, "status": a.status, "admitted_at": iso(a.admitted_at),
            "discharged_at": iso(a.discharged_at), "discharge_type": a.discharge_type,
            "transfers": [{"from_bed_id": t.from_bed_id, "to_bed_id": t.to_bed_id, "at": iso(t.at)} for t in trs],
            "cancel_reason": a.cancel_reason}


# ---- occupancy / gauge -----------------------------------------------------
def occupancy(session: Session, ward_id: str | None = None) -> dict:
    q = select(Ward)
    if ward_id:
        q = q.where(Ward.ward_id == ward_id)
    wards = session.scalars(q.order_by(Ward.name)).all()
    out, T, O, A = [], 0, 0, 0
    for w in wards:
        rows = dict(session.execute(select(Bed.status, func.count()).where(Bed.ward_id == w.ward_id)
                                    .group_by(Bed.status)).all())
        total, occ, av = sum(rows.values()), rows.get("occupied", 0), rows.get("available", 0)
        out.append({"ward_id": w.ward_id, "name": w.name, "ward_type": w.ward_type, "total": total,
                    "occupied": occ, "available": av, "occupancy_ratio": logic.occupancy_ratio(occ, total)})
        T, O, A = T + total, O + occ, A + av
    return {"as_of": iso(utcnow()), "total_beds": T, "occupied": O, "available": A, "other": T - O - A,
            "occupancy_ratio": logic.occupancy_ratio(O, T), "wards": out}


_gauge = {"sf": None, "at": 0.0, "val": []}
_glock = threading.Lock()


def _gauge_cb():
    sf = _gauge["sf"]
    if sf is None:
        return []
    with _glock:
        if time.time() - _gauge["at"] < 15:
            return _gauge["val"]
        s = sf()
        try:
            agg: dict[str, list[int]] = {}
            for w in occupancy(s)["wards"]:
                a = agg.setdefault(w["ward_type"], [0, 0])
                a[0] += w["occupied"]
                a[1] += w["total"]
            _gauge["val"] = [(logic.occupancy_ratio(o, t), {"ward": k}) for k, (o, t) in agg.items()]
        finally:
            s.close()
        _gauge["at"] = time.time()
        return _gauge["val"]


def install_gauge(app) -> None:
    _gauge["sf"] = app.state.session_factory
    _gauge["at"] = 0.0
    metrics.register_gauge("sh.beds.occupancy_ratio", _gauge_cb)


def _touch_gauge() -> None:
    _gauge["at"] = 0.0


# ---- wards ------------------------------------------------------------------
@router.get("/v1/wards")
def list_wards(params: PageParams = Depends(), session: Session = Depends(get_session), user=Depends(rd)):
    return paginate(session, select(Ward).order_by(Ward.name, Ward.ward_id), params, lambda w: ward_out(session, w))


@router.post("/v1/wards", status_code=201)
def create_ward(body: WardIn, request: Request, session: Session = Depends(get_session), user=Depends(wr)):
    require_admin(user)
    if session.scalar(select(Ward).where(Ward.name == body.name)):
        raise ConflictError("ward name exists")
    w = Ward(name=body.name, ward_type=body.ward_type)
    session.add(w)
    audit(session, request, user, "write", "ward", w.ward_id)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise ConflictError("ward name exists")
    return ward_out(session, w)


# ---- beds -------------------------------------------------------------------
@router.get("/v1/beds/occupancy")
def get_occupancy(ward_id: str | None = None, session: Session = Depends(get_session), user=Depends(ops)):
    return occupancy(session, ward_id)


@router.get("/v1/beds")
def list_beds(request: Request, ward_id: str | None = None, status: str | None = None,
              params: PageParams = Depends(), session: Session = Depends(get_session), user=Depends(rd)):
    q = select(Bed)
    if ward_id:
        q = q.where(Bed.ward_id == ward_id)
    if status:
        if status not in ("available", "occupied", "cleaning", "maintenance"):
            raise ValidationAppError("bad status", [{"field": "status", "issue": "invalid value"}])
        q = q.where(Bed.status == status)
    res = paginate(session, q.order_by(Bed.label, Bed.bed_id), params, lambda b: bed_out(session, b, user))
    if user.role != "receptionist":
        audit(session, request, user, "read", "bed")
        session.commit()
    return res


@router.post("/v1/beds", status_code=201)
def create_bed(body: BedIn, request: Request, session: Session = Depends(get_session), user=Depends(wr)):
    require_admin(user)
    if session.get(Ward, body.ward_id) is None:
        raise NotFoundError("ward not found")
    if session.scalar(select(Bed).where(Bed.label == body.label)):
        raise ConflictError("bed label exists")
    b = Bed(ward_id=body.ward_id, label=body.label)
    session.add(b)
    audit(session, request, user, "write", "bed", b.bed_id)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise ConflictError("bed label exists")
    _touch_gauge()
    return bed_out(session, b, user)


@router.put("/v1/beds/{bed_id}")
def update_bed(bed_id: str, body: BedUpdate, request: Request, session: Session = Depends(get_session),
               user=Depends(wr)):
    b = session.get(Bed, bed_id)
    if b is None:
        raise NotFoundError("bed not found")
    if body.status is None and body.label is None:
        raise ValidationAppError("nothing to update", [{"field": "status", "issue": "status or label required"}])
    if body.status is not None:
        if b.status == "occupied":
            raise AppError("bed is occupied", code="BED_OCCUPIED")
        b.status = body.status
    if body.label is not None:
        if body.label != b.label and session.scalar(select(Bed).where(Bed.label == body.label)):
            raise ConflictError("bed label exists")
        b.label = body.label
    audit(session, request, user, "write", "bed", b.bed_id)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise ConflictError("bed label exists")
    _touch_gauge()
    shlog.get_logger("bed_ward").info("bed.status_changed", status=b.status)
    return bed_out(session, b, user)


# ---- admissions ---------------------------------------------------------------
def _occupy(session: Session, bed_id: str) -> None:
    """Compare-and-set available -> occupied (one patient per bed)."""
    n = session.execute(update(Bed).where(Bed.bed_id == bed_id, Bed.status == "available")
                        .values(status="occupied")).rowcount
    if n != 1:
        raise AppError("bed is not available", code="BED_OCCUPIED")


def _get_adm(session: Session, admission_id: str) -> Admission:
    a = session.get(Admission, admission_id)
    if a is None:
        raise NotFoundError("admission not found")
    return a


@router.post("/v1/admissions", status_code=201)
def admit(body: AdmissionIn, request: Request, session: Session = Depends(get_session), user=Depends(wr)):
    bed = session.get(Bed, body.bed_id)
    if bed is None:
        raise NotFoundError("bed not found")
    if bed.status != "available":
        raise AppError("bed is not available", code="BED_OCCUPIED")
    if session.scalar(select(Admission.admission_id).where(Admission.patient_id == body.patient_id,
                                                          Admission.status == "admitted")):
        raise InvalidStateError("patient already admitted")
    try:
        _occupy(session, bed.bed_id)
        a = Admission(patient_id=body.patient_id, bed_id=bed.bed_id, ward_id=bed.ward_id,
                      encounter_id=body.encounter_id, admitting_doctor_id=body.admitting_doctor_id,
                      admitted_at=utcnow().replace(microsecond=0))
        session.add(a)
        session.flush()
        w = session.get(Ward, bed.ward_id)
        add_event(session, "PatientAdmitted",
                  {"admission_id": a.admission_id, "patient_id": a.patient_id, "bed_id": a.bed_id,
                   "ward_id": a.ward_id, "ward_type": w.ward_type, "admitting_doctor_id": a.admitting_doctor_id,
                   "admitted_at": iso(a.admitted_at)},
                  patient_id=a.patient_id, correlation_id=f"c-adm-{a.admission_id}")
        audit(session, request, user, "write", "admission", a.admission_id, a.patient_id)
        session.commit()
    except IntegrityError:
        session.rollback()
        raise AppError("bed or patient already in an active admission", code="BED_OCCUPIED")
    except Exception:
        session.rollback()
        raise
    _touch_gauge()
    shlog.get_logger("bed_ward").info("admission.created", operation="admit", status="admitted")
    return adm_out(session, a)


@router.get("/v1/admissions")
def list_admissions(request: Request, patient_id: str | None = None, status: str | None = None,
                    ward_id: str | None = None, params: PageParams = Depends(),
                    session: Session = Depends(get_session), user=Depends(rd)):
    q = select(Admission)
    if patient_id:
        q = q.where(Admission.patient_id == patient_id)
    if status:
        if status not in ("admitted", "discharged", "cancelled"):
            raise ValidationAppError("bad status", [{"field": "status", "issue": "invalid value"}])
        q = q.where(Admission.status == status)
    if ward_id:
        q = q.where(Admission.ward_id == ward_id)
    res = paginate(session, q.order_by(Admission.admitted_at.desc(), Admission.admission_id), params,
                   lambda a: adm_out(session, a))
    audit(session, request, user, "read", "admission", None, patient_id)
    session.commit()
    return res


@router.get("/v1/admissions/{admission_id}")
def get_admission(admission_id: str, request: Request, session: Session = Depends(get_session), user=Depends(rd)):
    a = _get_adm(session, admission_id)
    audit(session, request, user, "read", "admission", a.admission_id, a.patient_id)
    session.commit()
    return adm_out(session, a)


@router.post("/v1/admissions/{admission_id}/transfer")
def transfer(admission_id: str, body: TransferIn, request: Request, session: Session = Depends(get_session),
             user=Depends(wr)):
    a = _get_adm(session, admission_id)
    if a.status != "admitted":
        raise InvalidStateError("admission is not active")
    to = session.get(Bed, body.to_bed_id)
    if to is None:
        raise NotFoundError("bed not found")
    if to.bed_id == a.bed_id or to.status != "available":
        raise AppError("bed is not available", code="BED_OCCUPIED")
    try:
        _occupy(session, to.bed_id)
        old_bed, old_ward = a.bed_id, a.ward_id
        session.execute(update(Bed).where(Bed.bed_id == old_bed).values(status="available"))
        session.add(BedTransfer(admission_id=a.admission_id, from_bed_id=old_bed, to_bed_id=to.bed_id,
                                from_ward_id=old_ward, to_ward_id=to.ward_id, at=utcnow().replace(microsecond=0),
                                reason=body.reason))
        a.bed_id, a.ward_id = to.bed_id, to.ward_id
        audit(session, request, user, "write", "admission", a.admission_id, a.patient_id)
        session.commit()
    except IntegrityError:
        session.rollback()
        raise AppError("bed is not available", code="BED_OCCUPIED")
    except Exception:
        session.rollback()
        raise
    _touch_gauge()
    return adm_out(session, a)


@router.post("/v1/admissions/{admission_id}/discharge")
def discharge(admission_id: str, request: Request, body: DischargeIn | None = None,
              session: Session = Depends(get_session), user=Depends(wr)):
    a = _get_adm(session, admission_id)
    if a.status != "admitted":
        raise InvalidStateError("admission is not active")
    body = body or DischargeIn()
    a.status, a.discharged_at, a.discharge_type = "discharged", utcnow().replace(microsecond=0), body.discharge_type
    if a.discharged_at < a.admitted_at:
        a.discharged_at = a.admitted_at
    session.execute(update(Bed).where(Bed.bed_id == a.bed_id).values(status="available"))
    trs = session.scalars(select(BedTransfer).where(BedTransfer.admission_id == a.admission_id)
                          .order_by(BedTransfer.id)).all()
    ward_types = {w.ward_id: w.ward_type for w in session.scalars(select(Ward)).all()}
    stays = logic.build_stays(a.admitted_at, a.discharged_at, a.ward_id, ward_types.get(a.ward_id),
                              [(t.at, t.from_ward_id, t.to_ward_id) for t in trs], ward_types)
    for s in stays:
        s["from"], s["to"] = iso(s["from"]), iso(s["to"])
    add_event(session, "PatientDischarged",
              {"admission_id": a.admission_id, "patient_id": a.patient_id, "bed_id": a.bed_id, "ward_id": a.ward_id,
               "ward_type": ward_types.get(a.ward_id), "admitted_at": iso(a.admitted_at),
               "discharged_at": iso(a.discharged_at), "stays": stays},
              patient_id=a.patient_id, correlation_id=f"c-adm-{a.admission_id}")
    audit(session, request, user, "write", "admission", a.admission_id, a.patient_id)
    session.commit()
    _touch_gauge()
    return adm_out(session, a)


@router.post("/v1/admissions/{admission_id}/cancel")
def cancel(admission_id: str, body: CancelIn, request: Request, session: Session = Depends(get_session),
           user=Depends(wr)):
    a = _get_adm(session, admission_id)
    if not logic.can_cancel(a.status):
        raise AppError("admission cannot be cancelled", code="ADMISSION_NOT_CANCELLABLE")
    a.status, a.cancel_reason = "cancelled", body.reason
    session.execute(update(Bed).where(Bed.bed_id == a.bed_id).values(status="available"))
    w = session.get(Ward, a.ward_id)
    add_event(session, "AdmissionCancelled",
              {"admission_id": a.admission_id, "patient_id": a.patient_id, "bed_id": a.bed_id, "ward_id": a.ward_id,
               "ward_type": w.ward_type, "reason_code": logic.reason_code(body.reason),
               "cancelled_at": iso(utcnow())},
              patient_id=a.patient_id, correlation_id=f"c-adm-{a.admission_id}")
    audit(session, request, user, "write", "admission", a.admission_id, a.patient_id)
    session.commit()
    _touch_gauge()
    return adm_out(session, a)
