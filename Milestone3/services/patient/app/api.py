"""Patient endpoints pt1-pt10 (02 section 2)."""
from __future__ import annotations

import json
from datetime import date, datetime

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from common import auth
from common import logging as shlog
from common.audit import write_audit
from common.db import get_session, utcnow
from common.errors import (
    DuplicatePatientError,
    ForbiddenError,
    NotFoundError,
    RuleViolationError,
    ValidationAppError,
)
from common.events.outbox import add_event
from common.ids import new_id
from common.pagination import PageParams, paginate
from common.pseudonym import patient_ref

from . import logic
from .models import Patient, PatientInsurance
from .schemas import ConsentUpdate, DuplicateCheckIn, InsuranceIn, PatientCreate, PatientUpdate

router = APIRouter()
log = shlog.get_logger("patient")
SERVICE = "patient-service"

R_ALL_READ = ("receptionist", "doctor", "nurse", "lab_technician", "pharmacist", "billing_officer", "administrator")
R_WITH_P = ("patient",) + R_ALL_READ


def iso(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def purpose_for(request: Request, user: auth.User) -> str:
    p = request.headers.get("x-purpose")
    if p:
        if p not in logic.PURPOSES:
            raise ValidationAppError("unknown purpose", [{"field": "X-Purpose", "issue": "unknown value"}])
        return p
    return "self_service" if user.role == "patient" else "registration"


def _audit(session: Session, request: Request, user: auth.User, action: str, patient_id: str | None,
           purpose: str | None = None) -> None:
    write_audit(session, user, action, ("patient", patient_id), purpose=purpose or purpose_for(request, user),
                patient_ref=patient_ref(patient_id),
                source_ip=request.client.host if request.client else None)


def consent_out(p: Patient) -> dict:
    return {"data_processing": bool(p.consent_data_processing), "notifications": bool(p.consent_notifications),
            "ai_assistance": bool(p.consent_ai_assistance), "preference_storage": bool(p.consent_preference_storage),
            "updated_at": iso(p.consent_updated_at), "updated_by_sub": p.consent_updated_by_sub}


def insurance_out(i: PatientInsurance | None) -> dict | None:
    if i is None:
        return None
    return {"provider": i.insurer, "policy_number": i.policy_id, "member_id": i.member_id,
            "valid_to": i.valid_to.isoformat() if i.valid_to else None, "updated_at": iso(i.updated_at),
            "valid_from": i.valid_from.isoformat() if i.valid_from else None,
            "sum_insured_minor": i.sum_insured_minor, "status": (i.status or "ACTIVE").lower()}


def minimal_out(p: Patient) -> dict:
    return {"patient_id": p.patient_id, "full_name": p.full_name, "date_of_birth": p.date_of_birth.isoformat(),
            "sex": p.sex}


def list_item(p: Patient, role: str, match_fields: list[str] | None = None) -> dict:
    d = minimal_out(p)
    d["status"] = p.status
    if role == "receptionist":
        d["phone"] = p.phone
    if match_fields is not None:
        d["match_fields"] = match_fields
    return d


def patient_out(p: Patient, ins: PatientInsurance | None, role: str) -> dict:
    view = logic.view_for_role(role)
    if view == "minimal":
        return minimal_out(p)
    d = {**minimal_out(p), "phone": p.phone, "email": p.email,
         "address": json.loads(p.address_json) if p.address_json else None,
         "preferred_channel": p.preferred_channel, "preferred_language": p.preferred_language,
         "emergency_contacts": json.loads(p.emergency_contacts_json or "[]"), "consent": consent_out(p)}
    if view == "full":
        d["insurance"] = insurance_out(ins)
    d.update(status=p.status, created_at=iso(p.created_at), updated_at=iso(p.updated_at))
    return d


def _get(session: Session, patient_id: str) -> Patient:
    p = session.get(Patient, patient_id)
    if not p:
        raise NotFoundError("patient not found")
    return p


def _ins(session: Session, patient_id: str) -> PatientInsurance | None:
    return session.get(PatientInsurance, patient_id)


def find_duplicates(session: Session, full_name: str, dob: date, phone: str, limit: int = 5) -> list[Patient]:
    key = logic.dup_key(full_name, dob, phone)
    return list(session.scalars(select(Patient).where(Patient.dup_key == key).order_by(Patient.patient_id)
                                .limit(limit)).all())


@router.post("/v1/patients", status_code=201)
def register_patient(body: PatientCreate, request: Request, session: Session = Depends(get_session),
                     user: auth.User = Depends(auth.require_role("receptionist"))):
    if not body.consent.data_processing:
        raise RuleViolationError("consent_required: data_processing consent must be true")
    purpose = purpose_for(request, user)
    dups = find_duplicates(session, body.full_name, body.date_of_birth, body.phone)
    if dups and not body.force_create:
        log.info("patient.duplicate_detected", status=409)
        raise DuplicatePatientError("possible duplicate patient",
                                    [{"field": "duplicate", "issue": d.patient_id} for d in dups])
    if dups:
        purpose = "registration"
    now = utcnow()
    p = Patient(patient_id=new_id("P"), full_name=body.full_name, name_key=logic.name_key(body.full_name),
                date_of_birth=body.date_of_birth, sex=body.sex, phone=body.phone, email=body.email,
                address_json=json.dumps(body.address.model_dump()) if body.address else None,
                preferred_channel=body.preferred_channel, preferred_language=body.preferred_language,
                emergency_contacts_json=json.dumps([c.model_dump() for c in body.emergency_contacts]),
                dup_key=logic.dup_key(body.full_name, body.date_of_birth, body.phone), status="active",
                consent_data_processing=True, consent_notifications=body.consent.notifications,
                consent_ai_assistance=body.consent.ai_assistance,
                consent_preference_storage=body.consent.preference_storage, consent_updated_at=now,
                consent_updated_by_sub=user.sub, created_by_sub=user.sub, created_at=now, updated_at=now)
    session.add(p)
    ins = None
    if body.insurance:
        ins = PatientInsurance(patient_id=p.patient_id, insurer=body.insurance.provider,
                               policy_id=body.insurance.policy_number, member_id=body.insurance.member_id,
                               valid_to=body.insurance.valid_to, status="ACTIVE", updated_at=now,
                               updated_by_sub=user.sub)
        session.add(ins)
    session.flush()
    add_event(session, "PatientRegistered",
              {"patient_id": p.patient_id, "payer_type": "insured" if ins else "self", "consent_recorded": True},
              patient_id=p.patient_id, producer=SERVICE)
    _audit(session, request, user, "write", p.patient_id, purpose)
    session.commit()
    log.info("patient.registered", user_role=user.role, status=201, patient_ref=patient_ref(p.patient_id))
    return patient_out(p, ins, user.role)


@router.post("/v1/patients/duplicate-check")
def duplicate_check(body: DuplicateCheckIn, request: Request, session: Session = Depends(get_session),
                    user: auth.User = Depends(auth.require_role("receptionist"))):
    dups = find_duplicates(session, body.full_name, body.date_of_birth, body.phone)
    _audit(session, request, user, "read", None)
    session.commit()
    return {"duplicates": [list_item(d, user.role, list(logic.MATCH_FIELDS)) for d in dups],
            "has_duplicates": bool(dups)}


@router.get("/v1/patients")
def search_patients(request: Request, params: PageParams = Depends(), q: str | None = None, phone: str | None = None,
                    date_of_birth: date | None = None, patient_id: str | None = None,
                    session: Session = Depends(get_session), user: auth.User = Depends(auth.require_role(*R_ALL_READ))):
    if not any([q, phone, date_of_birth, patient_id]):
        raise ValidationAppError("at least one filter is required", [{"field": "q", "issue": "filter required"}])
    stmt = select(Patient)
    if q is not None:
        k = logic.name_key(q)
        if len(k) < 2:
            raise ValidationAppError("q too short", [{"field": "q", "issue": "min 2 characters"}])
        stmt = stmt.where(Patient.name_key.like(f"%{k}%"))
    if phone:
        stmt = stmt.where(Patient.phone == phone)
    if date_of_birth:
        stmt = stmt.where(Patient.date_of_birth == date_of_birth)
    if patient_id:
        stmt = stmt.where(Patient.patient_id == patient_id)
    stmt = stmt.order_by(Patient.full_name, Patient.patient_id)
    out = paginate(session, stmt, params, lambda p: list_item(p, user.role))
    _audit(session, request, user, "read", None)
    session.commit()
    return out


@router.get("/v1/patients/{patient_id}")
def get_patient(patient_id: str, request: Request, session: Session = Depends(get_session),
                user: auth.User = Depends(auth.require_role(*R_WITH_P))):
    auth.patient_scope(user, patient_id)
    p = _get(session, patient_id)
    out = patient_out(p, _ins(session, patient_id), user.role)
    _audit(session, request, user, "read", patient_id)
    session.commit()
    return out


@router.put("/v1/patients/{patient_id}")
def update_patient(patient_id: str, body: PatientUpdate, request: Request, session: Session = Depends(get_session),
                   user: auth.User = Depends(auth.require_role("patient", "receptionist"))):
    auth.patient_scope(user, patient_id)
    fields = body.model_fields_set
    if not fields:
        raise ValidationAppError("at least one field is required", [{"field": "body", "issue": "empty update"}])
    if user.role == "patient" and not fields <= logic.CONTACT_FIELDS:
        write_audit(session, user, "deny", ("patient", patient_id), purpose="self_service",
                    patient_ref=patient_ref(patient_id), outcome="failure")
        session.commit()
        raise ForbiddenError("access denied")
    p = _get(session, patient_id)
    data = body.model_dump(mode="json", exclude_unset=True)
    for f in fields:
        v = data[f]
        if f == "address":
            p.address_json = json.dumps(v) if v is not None else None
        elif f == "emergency_contacts":
            p.emergency_contacts_json = json.dumps(v or [])
        elif f == "date_of_birth":
            if body.date_of_birth is None or body.date_of_birth >= date.today():
                raise ValidationAppError("invalid date_of_birth", [{"field": f, "issue": "must be a past date"}])
            p.date_of_birth = body.date_of_birth
        elif v is None and f not in ("email",):
            raise ValidationAppError("field cannot be null", [{"field": f, "issue": "null not allowed"}])
        else:
            setattr(p, f, v)
    p.name_key = logic.name_key(p.full_name)
    p.dup_key = logic.dup_key(p.full_name, p.date_of_birth, p.phone)
    p.updated_at = utcnow()
    _audit(session, request, user, "write", patient_id)
    session.commit()
    log.info("patient.updated", user_role=user.role, status=200, patient_ref=patient_ref(patient_id))
    return patient_out(p, _ins(session, patient_id), user.role)


@router.get("/v1/patients/{patient_id}/consent")
def get_consent(patient_id: str, request: Request, session: Session = Depends(get_session),
                user: auth.User = Depends(auth.require_scope("patient:contact:read", roles=(
                    "patient", "receptionist", "doctor", "nurse")))):
    auth.patient_scope(user, patient_id)
    p = _get(session, patient_id)
    _audit(session, request, user, "read", patient_id)
    session.commit()
    return consent_out(p)


@router.put("/v1/patients/{patient_id}/consent")
def put_consent(patient_id: str, body: ConsentUpdate, request: Request, session: Session = Depends(get_session),
                user: auth.User = Depends(auth.require_role("patient", "receptionist"))):
    auth.patient_scope(user, patient_id)
    fields = body.model_fields_set
    if not fields:
        raise ValidationAppError("at least one field is required", [{"field": "body", "issue": "empty update"}])
    p = _get(session, patient_id)
    if "data_processing" in fields and body.data_processing is not True:
        raise RuleViolationError("withdrawing data_processing consent is not supported")
    for f in ("notifications", "ai_assistance", "preference_storage"):
        if f in fields:
            v = getattr(body, f)
            if v is None:
                raise ValidationAppError("field cannot be null", [{"field": f, "issue": "null not allowed"}])
            setattr(p, "consent_" + f, v)
    p.consent_updated_at = utcnow()
    p.consent_updated_by_sub = user.sub
    _audit(session, request, user, "write", patient_id)
    session.commit()
    log.info("patient.consent_recorded", user_role=user.role, status=200, patient_ref=patient_ref(patient_id))
    return consent_out(p)


@router.get("/v1/patients/{patient_id}/contact")
def get_contact(patient_id: str, request: Request, session: Session = Depends(get_session),
                user: auth.User = Depends(auth.require_scope("patient:contact:read",
                                                             roles=("patient", "receptionist")))):
    auth.patient_scope(user, patient_id)
    p = _get(session, patient_id)
    _audit(session, request, user, "read", patient_id, "operations" if user.role == "service" else None)
    session.commit()
    return {"patient_id": p.patient_id, "phone": p.phone, "email": p.email, "preferred_channel": p.preferred_channel,
            "preferred_language": p.preferred_language, "notifications_consent": bool(p.consent_notifications)}


@router.get("/v1/patients/{patient_id}/insurance")
def get_insurance(patient_id: str, request: Request, session: Session = Depends(get_session),
                  user: auth.User = Depends(auth.require_scope("patient:insurance:read", roles=(
                      "patient", "receptionist", "billing_officer")))):
    auth.patient_scope(user, patient_id)
    _get(session, patient_id)
    ins = _ins(session, patient_id)
    if ins is None:
        raise NotFoundError("no insurance on file")
    _audit(session, request, user, "read", patient_id, "billing" if user.role != "patient" else None)
    session.commit()
    return insurance_out(ins)


@router.put("/v1/patients/{patient_id}/insurance")
def put_insurance(patient_id: str, body: InsuranceIn, request: Request, session: Session = Depends(get_session),
                  user: auth.User = Depends(auth.require_role("receptionist", "billing_officer"))):
    _get(session, patient_id)
    ins = _ins(session, patient_id)
    now = utcnow()
    if ins is None:
        ins = PatientInsurance(patient_id=patient_id, insurer=body.provider, policy_id=body.policy_number,
                               member_id=body.member_id, valid_to=body.valid_to, status="ACTIVE", updated_at=now,
                               updated_by_sub=user.sub)
        session.add(ins)
    else:
        ins.insurer, ins.policy_id, ins.member_id = body.provider, body.policy_number, body.member_id
        ins.valid_to, ins.updated_at, ins.updated_by_sub = body.valid_to, now, user.sub
    _audit(session, request, user, "write", patient_id, "billing" if user.role == "billing_officer" else None)
    session.commit()
    return insurance_out(ins)
