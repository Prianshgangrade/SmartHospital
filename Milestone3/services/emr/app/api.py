"""EMR REST endpoints em1..em23 (02 section 5)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from common import auth, metrics
from common import logging as shlog
from common.db import get_session, new_id, utcnow
from common.errors import (
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
    RuleViolationError,
    ValidationAppError,
)
from common.events.outbox import add_event
from common.pagination import PageParams, paginate
from common.pseudonym import patient_ref

from . import models as m
from . import schemas as sc
from .deps import access, audit
from .logic import closing_services, dumps, loads, nurse_may_write_kind, ts, unknown_tests
from .service import (
    allergy_out,
    diagnosis_out,
    draft_out,
    encounter_out,
    get_encounter,
    note_out,
    order_out,
    result_out,
    rx_out,
    vitals_out,
)

router = APIRouter(prefix="/v1", tags=["emr"])
log = shlog.get_logger("emr")

R = access("emr:R", scope="emr:read")
W_ANY = access("emr:W", "emr:Wvitals")


def _open(e: m.Encounter) -> None:
    if e.status != "open":
        raise InvalidStateError("encounter is not open")


def _commit(s: Session) -> None:
    s.commit()


# ---- encounters ----------------------------------------------------------------
@router.post("/encounters", status_code=201)
def create_encounter(body: sc.EncounterIn, request: Request, user=Depends(access("emr:W")),
                     s: Session = Depends(get_session)):
    if body.appointment_id:
        dup = s.scalars(select(m.Encounter).where(m.Encounter.appointment_id == body.appointment_id,
                                                  m.Encounter.status == "open")).first()
        if dup:
            raise InvalidStateError("an open encounter exists for this appointment")
    e = m.Encounter(encounter_id=new_id("E-"), patient_id=body.patient_id, doctor_id=user.doctor_id,
                    appointment_id=body.appointment_id, admission_id=body.admission_id, type=body.type,
                    status="open", chief_complaint=body.chief_complaint, opened_at=utcnow())
    s.add(e)
    audit(s, request, user, "write", "encounter", e.encounter_id, e.patient_id)
    s.flush()
    out = encounter_out(s, e)
    s.commit()
    return out


@router.get("/encounters")
def list_encounters(request: Request, patient_id: str | None = None, status: str | None = None,
                    doctor_id: str | None = None, appointment_id: str | None = None,
                    admission_id: str | None = None, page: PageParams = Depends(),
                    user=Depends(access("emr:R")), s: Session = Depends(get_session)):
    st = select(m.Encounter)
    for col, v in ((m.Encounter.patient_id, patient_id), (m.Encounter.status, status),
                   (m.Encounter.doctor_id, doctor_id), (m.Encounter.appointment_id, appointment_id),
                   (m.Encounter.admission_id, admission_id)):
        if v:
            st = st.where(col == v)
    st = st.order_by(m.Encounter.opened_at.desc(), m.Encounter.encounter_id)
    res = paginate(s, st, page, lambda e: encounter_out(s, e, full=False))
    audit(s, request, user, "read", "encounter", None, patient_id)
    s.commit()
    return res


@router.get("/encounters/{encounter_id}")
def get_enc(encounter_id: str, request: Request, user=Depends(access("emr:R", scope="emr:read")),
            s: Session = Depends(get_session)):
    e = get_encounter(s, encounter_id)
    out = encounter_out(s, e)
    audit(s, request, user, "read", "encounter", encounter_id, e.patient_id)
    s.commit()
    return out


@router.get("/encounters/{encounter_id}/summary")
def encounter_summary(encounter_id: str, request: Request, user=Depends(access("emr:Rsum", "emr:R")),
                      s: Session = Depends(get_session)):
    e = get_encounter(s, encounter_id)
    auth.patient_scope(user, e.patient_id)
    dx = s.scalars(select(m.DiagnosisRow).where(m.DiagnosisRow.encounter_id == encounter_id)
                   .order_by(m.DiagnosisRow.recorded_at))
    rx = s.scalars(select(m.PrescriptionRow).where(m.PrescriptionRow.encounter_id == encounter_id)
                   .order_by(m.PrescriptionRow.issued_at))
    items = [it for r in rx for it in loads(r.items_json, [])]
    d = s.scalars(select(m.SummaryDraftRow).where(m.SummaryDraftRow.encounter_id == encounter_id,
                                                  m.SummaryDraftRow.status == "approved")
                  .order_by(m.SummaryDraftRow.approved_at.desc())).first()
    out = {"encounter_id": e.encounter_id, "status": e.status, "opened_at": ts(e.opened_at),
           "closed_at": ts(e.closed_at), "diagnoses": [{"code": x.code, "label": x.label} for x in dx],
           "prescriptions": items, "approved_summary": d.text if d else None}
    audit(s, request, user, "read", "encounter_summary", encounter_id, e.patient_id)
    s.commit()
    return out


@router.post("/encounters/{encounter_id}/close")
def close_encounter(encounter_id: str, request: Request, body: sc.CloseIn | None = None,
                    user=Depends(access("emr:A")), s: Session = Depends(get_session)):
    e = get_encounter(s, encounter_id)
    _open(e)
    if not s.scalars(select(m.DiagnosisRow).where(m.DiagnosisRow.encounter_id == encounter_id)).first():
        raise RuleViolationError("cannot close an encounter without a diagnosis")
    if body and body.summary_draft_id:
        d = s.get(m.SummaryDraftRow, body.summary_draft_id)
        if d is None or d.encounter_id != encounter_id or d.status != "approved":
            raise RuleViolationError("summary draft must be an approved draft of this encounter")
        e.summary_draft_id = d.draft_id
    open_drafts = s.scalars(select(m.SummaryDraftRow).where(m.SummaryDraftRow.encounter_id == encounter_id,
                                                            m.SummaryDraftRow.status == "draft")).first()
    if open_drafts:
        raise RuleViolationError("resolve unapproved summary drafts before closing")
    e.status, e.closed_at = "closed", utcnow()
    add_event(s, "EncounterClosed", {
        "encounter_id": e.encounter_id, "patient_id": e.patient_id, "doctor_id": e.doctor_id,
        "appointment_id": e.appointment_id, "admission_id": e.admission_id,
        "encounter_type": "ipd" if e.type == "ipd" else "opd",
        "services": closing_services(e.type, e.department_code), "closed_at": ts(e.closed_at)},
        patient_id=e.patient_id)
    audit(s, request, user, "write", "encounter", encounter_id, e.patient_id)
    s.flush()
    out = encounter_out(s, e)
    s.commit()
    return out


# ---- vitals --------------------------------------------------------------------
@router.post("/encounters/{encounter_id}/vitals", status_code=201)
def add_vitals(encounter_id: str, body: sc.VitalsIn, request: Request, user=Depends(W_ANY),
               s: Session = Depends(get_session)):
    e = get_encounter(s, encounter_id)
    _open(e)
    v = m.VitalsRow(vitals_id=new_id("VT-"), encounter_id=encounter_id, patient_id=e.patient_id,
                    recorded_by_sub=user.sub, recorded_at=utcnow(), **body.model_dump())
    s.add(v)
    audit(s, request, user, "write", "vitals", v.vitals_id, e.patient_id)
    s.commit()
    return vitals_out(v)


@router.get("/vitals")
def list_vitals(request: Request, patient_id: str = Query(..., min_length=1), encounter_id: str | None = None,
                limit: int = Query(10, ge=1, le=50), user=Depends(R), s: Session = Depends(get_session)):
    st = select(m.VitalsRow).where(m.VitalsRow.patient_id == patient_id)
    if encounter_id:
        st = st.where(m.VitalsRow.encounter_id == encounter_id)
    rows = s.scalars(st.order_by(m.VitalsRow.recorded_at.desc(), m.VitalsRow.vitals_id).limit(limit)).all()
    audit(s, request, user, "read", "vitals", None, patient_id)
    s.commit()
    return {"items": [vitals_out(v) for v in rows]}


# ---- notes ---------------------------------------------------------------------
@router.post("/encounters/{encounter_id}/notes", status_code=201)
def add_note(encounter_id: str, body: sc.NoteIn, request: Request, user=Depends(W_ANY),
             s: Session = Depends(get_session)):
    e = get_encounter(s, encounter_id)
    if user.role == "nurse" and not nurse_may_write_kind(body.kind):
        raise ForbiddenError("nurses may only write nursing or triage notes")
    _open(e)
    n = m.NoteRow(note_id=new_id("N-"), encounter_id=encounter_id, kind=body.kind, text=body.text, version=1,
                  author_sub=user.sub, author_role=user.role, ai_generated=bool(request.headers.get("x-via-agent")),
                  created_at=utcnow())
    s.add(n)
    audit(s, request, user, "write", "note", n.note_id, e.patient_id)
    s.commit()
    return note_out(n)


def _versions(s: Session, note_id: str) -> list[m.NoteRow]:
    rows = list(s.scalars(select(m.NoteRow).where(m.NoteRow.note_id == note_id).order_by(m.NoteRow.version)))
    if not rows:
        raise NotFoundError("note not found")
    return rows


@router.post("/notes/{note_id}/amend", status_code=201)
def amend_note(note_id: str, body: sc.AmendIn, request: Request, user=Depends(W_ANY),
               s: Session = Depends(get_session)):
    rows = _versions(s, note_id)
    last = rows[-1]
    if user.role == "nurse" and not (nurse_may_write_kind(last.kind) and rows[0].author_sub == user.sub):
        raise ForbiddenError("nurses may only amend their own nursing or triage notes")
    n = m.NoteRow(note_id=note_id, encounter_id=last.encounter_id, kind=last.kind, text=body.text,
                  version=last.version + 1, author_sub=user.sub, author_role=user.role,
                  ai_generated=bool(request.headers.get("x-via-agent")), created_at=utcnow(),
                  amends_version=last.version, amend_reason=body.reason)
    s.add(n)
    e = s.get(m.Encounter, last.encounter_id)
    audit(s, request, user, "write", "note", note_id, e.patient_id if e else None)
    s.commit()
    return note_out(n)


@router.get("/notes/{note_id}/history")
def note_history(note_id: str, request: Request, user=Depends(access("emr:R")), s: Session = Depends(get_session)):
    rows = _versions(s, note_id)
    e = s.get(m.Encounter, rows[0].encounter_id)
    audit(s, request, user, "read", "note", note_id, e.patient_id if e else None)
    s.commit()
    return {"note_id": note_id, "versions": [note_out(n) for n in rows]}


# ---- diagnoses -----------------------------------------------------------------
@router.post("/encounters/{encounter_id}/diagnoses", status_code=201)
def add_diagnosis(encounter_id: str, body: sc.DiagnosisIn, request: Request, user=Depends(access("emr:W")),
                  s: Session = Depends(get_session)):
    e = get_encounter(s, encounter_id)
    _open(e)
    d = m.DiagnosisRow(diagnosis_id=new_id("DG-"), encounter_id=encounter_id, code=body.code, label=body.label,
                       type=body.type, recorded_at=utcnow())
    s.add(d)
    audit(s, request, user, "write", "diagnosis", d.diagnosis_id, e.patient_id)
    s.commit()
    return diagnosis_out(d)


# ---- allergies -----------------------------------------------------------------
@router.post("/patients/{patient_id}/allergies", status_code=201)
def add_allergy(patient_id: str, body: sc.AllergyIn, request: Request, user=Depends(W_ANY),
                s: Session = Depends(get_session)):
    a = m.AllergyRow(allergy_id=new_id("AL-"), patient_id=patient_id, substance=body.substance,
                     drug_class=body.drug_class, reaction=body.reaction, severity=body.severity, status="active",
                     recorded_by_sub=user.sub, recorded_at=utcnow())
    s.add(a)
    audit(s, request, user, "write", "allergy", a.allergy_id, patient_id)
    s.commit()
    return allergy_out(a)


@router.get("/allergies")
def list_allergies(request: Request, patient_id: str = Query(..., min_length=1),
                   status: str = Query("active", pattern="^(active|inactive)$"),
                   user=Depends(access("emr:R", "emr:Rrx", scope="emr:read")), s: Session = Depends(get_session)):
    rows = s.scalars(select(m.AllergyRow).where(m.AllergyRow.patient_id == patient_id,
                                                m.AllergyRow.status == status)
                     .order_by(m.AllergyRow.recorded_at, m.AllergyRow.allergy_id)).all()
    audit(s, request, user, "read", "allergy", None, patient_id)
    s.commit()
    return {"items": [allergy_out(a) for a in rows]}


@router.put("/allergies/{allergy_id}")
def update_allergy(allergy_id: str, body: sc.AllergyUpdate, request: Request, user=Depends(W_ANY),
                   s: Session = Depends(get_session)):
    a = s.get(m.AllergyRow, allergy_id)
    if a is None:
        raise NotFoundError("allergy not found")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(a, k, v)
    audit(s, request, user, "write", "allergy", allergy_id, a.patient_id)
    s.commit()
    return allergy_out(a)


# ---- lab orders ----------------------------------------------------------------
@router.post("/encounters/{encounter_id}/orders", status_code=201)
def create_order(encounter_id: str, body: sc.OrderIn, request: Request, user=Depends(access("lab:order")),
                 s: Session = Depends(get_session)):
    e = get_encounter(s, encounter_id)
    _open(e)
    if len(set(body.tests)) != len(body.tests):
        raise RuleViolationError("duplicate test codes")
    if unknown_tests(body.tests):
        raise RuleViolationError("unknown test code")
    o = m.LabOrderRow(order_id=new_id("LO-"), encounter_id=encounter_id, patient_id=e.patient_id,
                      doctor_id=user.doctor_id or e.doctor_id, tests_json=dumps(body.tests),
                      priority=body.priority, status="ordered", ordered_at=utcnow())
    s.add(o)
    add_event(s, "LabOrdered", {"order_id": o.order_id, "encounter_id": encounter_id, "patient_id": e.patient_id,
                                "doctor_id": o.doctor_id, "tests": body.tests, "priority": body.priority},
              patient_id=e.patient_id)
    audit(s, request, user, "write", "lab_order", o.order_id, e.patient_id)
    s.commit()
    return order_out(o)


@router.get("/orders")
def list_orders(request: Request, patient_id: str | None = None, encounter_id: str | None = None,
                status: str | None = None, page: PageParams = Depends(), user=Depends(R),
                s: Session = Depends(get_session)):
    st = select(m.LabOrderRow)
    for col, v in ((m.LabOrderRow.patient_id, patient_id), (m.LabOrderRow.encounter_id, encounter_id),
                   (m.LabOrderRow.status, status)):
        if v:
            st = st.where(col == v)
    res = paginate(s, st.order_by(m.LabOrderRow.ordered_at.desc(), m.LabOrderRow.order_id), page, order_out)
    audit(s, request, user, "read", "lab_order", None, patient_id)
    s.commit()
    return res


@router.get("/results")
def list_results(request: Request, encounter_id: str | None = None, patient_id: str | None = None,
                 order_id: str | None = None, page: PageParams = Depends(), user=Depends(R),
                 s: Session = Depends(get_session)):
    if not (encounter_id or patient_id or order_id):
        raise ValidationAppError("one of encounter_id, patient_id, order_id is required",
                                 [{"field": "encounter_id", "issue": "one filter required"}])
    st = select(m.ResultCopy)
    for col, v in ((m.ResultCopy.encounter_id, encounter_id), (m.ResultCopy.patient_id, patient_id),
                   (m.ResultCopy.order_id, order_id)):
        if v:
            st = st.where(col == v)
    res = paginate(s, st.order_by(m.ResultCopy.resulted_at.desc(), m.ResultCopy.result_ref), page, result_out)
    audit(s, request, user, "read", "result", order_id, patient_id)
    s.commit()
    return res


# ---- prescriptions -------------------------------------------------------------
@router.post("/prescriptions", status_code=201)
def create_prescription(body: sc.RxIn, request: Request, user=Depends(access("pharm:rx")),
                        s: Session = Depends(get_session)):
    e = get_encounter(s, body.encounter_id)
    _open(e)
    items = [it.model_dump() for it in body.items]
    r = m.PrescriptionRow(prescription_id=new_id("RX-"), encounter_id=e.encounter_id, patient_id=e.patient_id,
                          doctor_id=user.doctor_id or e.doctor_id, items_json=dumps(items), status="issued",
                          issued_at=utcnow())
    s.add(r)
    ev_items = [{k: it[k] for k in ("drug_id", "dose_mg", "frequency_per_day", "days", "quantity")} for it in items]
    add_event(s, "PrescriptionIssued", {"prescription_id": r.prescription_id, "encounter_id": e.encounter_id,
                                        "patient_id": e.patient_id, "doctor_id": r.doctor_id, "items": ev_items},
              patient_id=e.patient_id)
    audit(s, request, user, "write", "prescription", r.prescription_id, e.patient_id)
    s.commit()
    metrics.add("sh.prescriptions.issued", 1)
    log.info("prescription.issued", patient_ref=patient_ref(e.patient_id), status="issued")
    return rx_out(r)


@router.get("/prescriptions")
def list_prescriptions(request: Request, patient_id: str | None = None, encounter_id: str | None = None,
                       status: str | None = None, page: PageParams = Depends(),
                       user=Depends(access("emr:R", "emr:Rrx", scope="emr:read")),
                       s: Session = Depends(get_session)):
    st = select(m.PrescriptionRow)
    for col, v in ((m.PrescriptionRow.patient_id, patient_id), (m.PrescriptionRow.encounter_id, encounter_id),
                   (m.PrescriptionRow.status, status)):
        if v:
            st = st.where(col == v)
    res = paginate(s, st.order_by(m.PrescriptionRow.issued_at.desc(), m.PrescriptionRow.prescription_id), page, rx_out)
    audit(s, request, user, "read", "prescription", None, patient_id)
    s.commit()
    return res


@router.get("/prescriptions/{prescription_id}")
def get_prescription(prescription_id: str, request: Request,
                     user=Depends(access("emr:R", "emr:Rrx", scope="emr:read")), s: Session = Depends(get_session)):
    r = s.get(m.PrescriptionRow, prescription_id)
    if r is None:
        raise NotFoundError("prescription not found")
    audit(s, request, user, "read", "prescription", prescription_id, r.patient_id)
    s.commit()
    return rx_out(r)


# ---- AI summary drafts ---------------------------------------------------------
@router.post("/encounters/{encounter_id}/summary-drafts", status_code=201)
def create_draft(encounter_id: str, body: sc.DraftIn, request: Request,
                 user=Depends(access("emr:W", scope="emr:draft:write")), s: Session = Depends(get_session)):
    e = get_encounter(s, encounter_id)
    for old in s.scalars(select(m.SummaryDraftRow).where(m.SummaryDraftRow.encounter_id == encounter_id,
                                                         m.SummaryDraftRow.kind == body.kind,
                                                         m.SummaryDraftRow.status == "draft")):
        old.status = "superseded"
    d = m.SummaryDraftRow(draft_id=new_id("DRF-"), encounter_id=encounter_id, kind=body.kind, status="draft",
                          text=body.text, statements_json=dumps([x.model_dump() for x in body.statements]),
                          created_by_sub=user.sub, created_at=utcnow())
    s.add(d)
    audit(s, request, user, "write", "summary_draft", d.draft_id, e.patient_id)
    s.commit()
    return draft_out(d)


@router.get("/encounters/{encounter_id}/summary-drafts")
def list_drafts(encounter_id: str, request: Request, kind: str | None = None, status: str | None = None,
                user=Depends(R), s: Session = Depends(get_session)):
    e = get_encounter(s, encounter_id)
    st = select(m.SummaryDraftRow).where(m.SummaryDraftRow.encounter_id == encounter_id)
    if kind:
        st = st.where(m.SummaryDraftRow.kind == kind)
    if status:
        st = st.where(m.SummaryDraftRow.status == status)
    rows = s.scalars(st.order_by(m.SummaryDraftRow.created_at, m.SummaryDraftRow.draft_id)).all()
    audit(s, request, user, "read", "summary_draft", None, e.patient_id)
    s.commit()
    return {"items": [draft_out(d) for d in rows]}


@router.post("/summary-drafts/{draft_id}/approve")
def approve_draft(draft_id: str, request: Request, body: sc.ApproveIn | None = None, user=Depends(access("emr:A")),
                  s: Session = Depends(get_session)):
    d = s.get(m.SummaryDraftRow, draft_id)
    if d is None:
        raise NotFoundError("draft not found")
    if d.status != "draft":
        raise InvalidStateError("draft is not in status draft")
    if body and body.edited_text:
        hist = loads(d.history_json, [])
        hist.append({"text": d.text, "replaced_at": ts(utcnow()), "by_sub": user.sub})
        d.history_json, d.text = dumps(hist), body.edited_text
    d.status, d.approved_by_sub, d.approved_at = "approved", user.sub, utcnow()
    e = s.get(m.Encounter, d.encounter_id)
    audit(s, request, user, "write", "summary_draft", draft_id, e.patient_id if e else None)
    s.commit()
    return draft_out(d)
