"""EMR tables (SQLAlchemy 2; SQLite and Postgres)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from common.db import Base, utcnow


class Encounter(Base):
    __tablename__ = "encounters"
    encounter_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(24), index=True)
    doctor_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    appointment_id: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    admission_id: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    department_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    type: Mapped[str] = mapped_column(String(12), default="opd")
    status: Mapped[str] = mapped_column(String(12), default="open")
    chief_complaint: Mapped[str | None] = mapped_column(String(500), nullable=True)
    summary_draft_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class VitalsRow(Base):
    __tablename__ = "vitals"
    vitals_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    encounter_id: Mapped[str] = mapped_column(String(24), index=True)
    patient_id: Mapped[str] = mapped_column(String(24), index=True)
    temperature_c: Mapped[float] = mapped_column(Float)
    pulse_bpm: Mapped[int] = mapped_column(Integer)
    systolic_bp: Mapped[int] = mapped_column(Integer)
    diastolic_bp: Mapped[int] = mapped_column(Integer)
    spo2_pct: Mapped[int] = mapped_column(Integer)
    respiratory_rate: Mapped[int] = mapped_column(Integer)
    weight_kg: Mapped[float | None] = mapped_column(Float, nullable=True)
    height_cm: Mapped[float | None] = mapped_column(Float, nullable=True)
    recorded_by_sub: Mapped[str] = mapped_column(String(64))
    recorded_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class NoteRow(Base):
    """One row per note version; all versions share note_id. Old versions are never updated."""
    __tablename__ = "notes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    note_id: Mapped[str] = mapped_column(String(24), index=True)
    encounter_id: Mapped[str] = mapped_column(String(24), index=True)
    kind: Mapped[str] = mapped_column(String(12))
    text: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)
    author_sub: Mapped[str] = mapped_column(String(64))
    author_role: Mapped[str] = mapped_column(String(32))
    ai_generated: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    amends_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    amend_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)


class DiagnosisRow(Base):
    __tablename__ = "diagnoses"
    diagnosis_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    encounter_id: Mapped[str] = mapped_column(String(24), index=True)
    code: Mapped[str] = mapped_column(String(10))
    label: Mapped[str] = mapped_column(String(200))
    type: Mapped[str] = mapped_column(String(12), default="primary")
    recorded_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AllergyRow(Base):
    __tablename__ = "allergies"
    allergy_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(24), index=True)
    substance: Mapped[str] = mapped_column(String(100))
    drug_class: Mapped[str | None] = mapped_column(String(40), nullable=True)
    reaction: Mapped[str] = mapped_column(String(200))
    severity: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(12), default="active")
    recorded_by_sub: Mapped[str] = mapped_column(String(64))
    recorded_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class LabOrderRow(Base):
    __tablename__ = "emr_lab_orders"
    order_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    encounter_id: Mapped[str] = mapped_column(String(24), index=True)
    patient_id: Mapped[str] = mapped_column(String(24), index=True)
    doctor_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    tests_json: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(10), default="routine")
    status: Mapped[str] = mapped_column(String(20), default="ordered")
    ordered_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PrescriptionRow(Base):
    __tablename__ = "prescriptions"
    prescription_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    encounter_id: Mapped[str] = mapped_column(String(24), index=True)
    patient_id: Mapped[str] = mapped_column(String(24), index=True)
    doctor_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    items_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="issued")
    issued_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ResultCopy(Base):
    __tablename__ = "result_copies"
    result_ref: Mapped[str] = mapped_column(String(24), primary_key=True)
    order_id: Mapped[str] = mapped_column(String(24), index=True)
    encounter_id: Mapped[str] = mapped_column(String(24), index=True)
    patient_id: Mapped[str] = mapped_column(String(24), index=True)
    results_json: Mapped[str] = mapped_column(Text)
    abnormal: Mapped[bool] = mapped_column(Boolean, default=False)
    resulted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SummaryDraftRow(Base):
    __tablename__ = "summary_drafts"
    draft_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    encounter_id: Mapped[str] = mapped_column(String(24), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(12), default="draft")
    text: Mapped[str] = mapped_column(Text)
    statements_json: Mapped[str] = mapped_column(Text, default="[]")
    history_json: Mapped[str] = mapped_column(Text, default="[]")
    created_by_sub: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    approved_by_sub: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AdmissionLink(Base):
    __tablename__ = "admission_links"
    admission_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(12), default="admitted")  # admitted|discharged|cancelled
    discharged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
