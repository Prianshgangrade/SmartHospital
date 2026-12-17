"""Serializers and shared DB helpers."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from common.errors import NotFoundError

from . import models as m
from .logic import loads, ts


def allergy_out(a: m.AllergyRow) -> dict:
    return {"allergy_id": a.allergy_id, "patient_id": a.patient_id, "substance": a.substance,
            "drug_class": a.drug_class, "reaction": a.reaction, "severity": a.severity, "status": a.status,
            "recorded_by_sub": a.recorded_by_sub, "recorded_at": ts(a.recorded_at)}


def vitals_out(v: m.VitalsRow) -> dict:
    return {"vitals_id": v.vitals_id, "encounter_id": v.encounter_id, "patient_id": v.patient_id,
            "temperature_c": v.temperature_c, "pulse_bpm": v.pulse_bpm, "systolic_bp": v.systolic_bp,
            "diastolic_bp": v.diastolic_bp, "spo2_pct": v.spo2_pct, "respiratory_rate": v.respiratory_rate,
            "weight_kg": v.weight_kg, "height_cm": v.height_cm, "recorded_by_sub": v.recorded_by_sub,
            "recorded_at": ts(v.recorded_at)}


def note_out(n: m.NoteRow) -> dict:
    return {"note_id": n.note_id, "encounter_id": n.encounter_id, "kind": n.kind, "text": n.text,
            "version": n.version, "author_sub": n.author_sub, "author_role": n.author_role,
            "ai_generated": n.ai_generated, "created_at": ts(n.created_at), "amends_version": n.amends_version,
            "amend_reason": n.amend_reason}


def diagnosis_out(d: m.DiagnosisRow) -> dict:
    return {"diagnosis_id": d.diagnosis_id, "code": d.code, "label": d.label, "type": d.type,
            "recorded_at": ts(d.recorded_at)}


def order_out(o: m.LabOrderRow) -> dict:
    return {"order_id": o.order_id, "encounter_id": o.encounter_id, "patient_id": o.patient_id,
            "doctor_id": o.doctor_id, "tests": loads(o.tests_json, []), "priority": o.priority,
            "status": o.status, "ordered_at": ts(o.ordered_at)}


def rx_out(r: m.PrescriptionRow) -> dict:
    return {"prescription_id": r.prescription_id, "encounter_id": r.encounter_id, "patient_id": r.patient_id,
            "doctor_id": r.doctor_id, "items": loads(r.items_json, []), "status": r.status,
            "issued_at": ts(r.issued_at)}


def result_out(r: m.ResultCopy) -> dict:
    return {"order_id": r.order_id, "encounter_id": r.encounter_id, "patient_id": r.patient_id,
            "results": loads(r.results_json, []), "resulted_at": ts(r.resulted_at)}


def draft_out(d: m.SummaryDraftRow) -> dict:
    return {"draft_id": d.draft_id, "encounter_id": d.encounter_id, "kind": d.kind, "status": d.status,
            "text": d.text, "statements": loads(d.statements_json, []), "ai_generated": True,
            "created_by_sub": d.created_by_sub, "created_at": ts(d.created_at),
            "approved_by_sub": d.approved_by_sub, "approved_at": ts(d.approved_at)}


def active_allergies(s: Session, patient_id: str) -> list[m.AllergyRow]:
    return list(s.scalars(select(m.AllergyRow).where(m.AllergyRow.patient_id == patient_id,
                                                     m.AllergyRow.status == "active")
                          .order_by(m.AllergyRow.recorded_at, m.AllergyRow.allergy_id)))


def current_notes(s: Session, encounter_id: str) -> list[m.NoteRow]:
    latest = (select(m.NoteRow.note_id, func.max(m.NoteRow.version).label("v"))
              .where(m.NoteRow.encounter_id == encounter_id).group_by(m.NoteRow.note_id).subquery())
    return list(s.scalars(select(m.NoteRow).join(latest, (m.NoteRow.note_id == latest.c.note_id)
                                                 & (m.NoteRow.version == latest.c.v))
                          .order_by(m.NoteRow.created_at, m.NoteRow.id)))


def encounter_out(s: Session, e: m.Encounter, full: bool = True) -> dict:
    al = active_allergies(s, e.patient_id)
    out = {"encounter_id": e.encounter_id, "patient_id": e.patient_id, "doctor_id": e.doctor_id,
           "appointment_id": e.appointment_id, "admission_id": e.admission_id, "type": e.type,
           "status": e.status, "chief_complaint": e.chief_complaint, "allergy_alert": bool(al),
           "allergies": [allergy_out(a) for a in al], "vitals": None, "notes": None, "diagnoses": None,
           "orders": None, "prescriptions": None, "opened_at": ts(e.opened_at), "closed_at": ts(e.closed_at)}
    if full:
        eid = e.encounter_id
        out["vitals"] = [vitals_out(v) for v in s.scalars(select(m.VitalsRow).where(m.VitalsRow.encounter_id == eid)
                                                          .order_by(m.VitalsRow.recorded_at, m.VitalsRow.vitals_id))]
        out["notes"] = [note_out(n) for n in current_notes(s, eid)]
        out["diagnoses"] = [diagnosis_out(d) for d in s.scalars(select(m.DiagnosisRow).where(
            m.DiagnosisRow.encounter_id == eid).order_by(m.DiagnosisRow.recorded_at, m.DiagnosisRow.diagnosis_id))]
        out["orders"] = [order_out(o) for o in s.scalars(select(m.LabOrderRow).where(
            m.LabOrderRow.encounter_id == eid).order_by(m.LabOrderRow.ordered_at, m.LabOrderRow.order_id))]
        out["prescriptions"] = [rx_out(r) for r in s.scalars(select(m.PrescriptionRow).where(
            m.PrescriptionRow.encounter_id == eid).order_by(m.PrescriptionRow.issued_at,
                                                            m.PrescriptionRow.prescription_id))]
    return out


def get_encounter(s: Session, encounter_id: str) -> m.Encounter:
    e = s.get(m.Encounter, encounter_id)
    if e is None:
        raise NotFoundError("encounter not found")
    return e
