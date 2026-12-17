"""Billing tables (04 section 9, simplified). Money is stored as integer minor units (paise)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from common.db import Base, utcnow


class PatientAccount(Base):
    __tablename__ = "patient_accounts"
    patient_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    payer_type: Mapped[str] = mapped_column(String(7), default="self")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Tariff(Base):
    __tablename__ = "tariff"
    tariff_code: Mapped[str] = mapped_column(String(40), primary_key=True)
    description: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(16))
    unit_price_minor: Mapped[int] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_by_sub: Mapped[str | None] = mapped_column(String(64), nullable=True)


class AdmissionState(Base):
    """Per-admission ledger state; status void doubles as the tombstone of an early AdmissionCancelled."""
    __tablename__ = "admission_ledgers"
    admission_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(8), default="open")  # open|closed|void
    admitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    discharged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ward_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Charge(Base):
    __tablename__ = "charges"
    __table_args__ = (UniqueConstraint("source_event_id", "line_key", name="uq_charges_event_line"),)
    charge_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(24), index=True)
    encounter_id: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    admission_id: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    tariff_code: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(16))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price_minor: Mapped[int] = mapped_column(Integer)
    amount_minor: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(8), default="pending")
    source: Mapped[str] = mapped_column(String(8), default="event")
    source_event_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    line_key: Mapped[str] = mapped_column(String(80))
    invoice_id: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    void_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_by_sub: Mapped[str] = mapped_column(String(64), default="svc:billing-service")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Invoice(Base):
    __tablename__ = "invoices"
    invoice_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(24), index=True)
    type: Mapped[str] = mapped_column(String(3))
    encounter_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    admission_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    origin: Mapped[str] = mapped_column(String(6), default="AUTO")
    status: Mapped[str] = mapped_column(String(14), default="issued")
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    subtotal_minor: Mapped[int] = mapped_column(Integer)
    total_minor: Mapped[int] = mapped_column(Integer)
    paid_total_minor: Mapped[int] = mapped_column(Integer, default=0)
    blob_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    issued_by_sub: Mapped[str] = mapped_column(String(64), default="svc:billing-service")


class InvoiceLine(Base):
    __tablename__ = "invoice_lines"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[str] = mapped_column(String(24), ForeignKey("invoices.invoice_id"), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    charge_id: Mapped[str] = mapped_column(String(24))
    tariff_code: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(16))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price_minor: Mapped[int] = mapped_column(Integer)
    line_total_minor: Mapped[int] = mapped_column(Integer)


class Payment(Base):
    __tablename__ = "payments"
    payment_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    invoice_id: Mapped[str] = mapped_column(String(24), index=True)
    amount_minor: Mapped[int] = mapped_column(Integer)
    method: Mapped[str] = mapped_column(String(12))
    reference: Mapped[str | None] = mapped_column(String(80), nullable=True)
    received_by_sub: Mapped[str] = mapped_column(String(64))
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ClaimDocument(Base):
    __tablename__ = "claim_documents"
    document_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    invoice_id: Mapped[str] = mapped_column(String(24), index=True)
    doc_type: Mapped[str] = mapped_column(String(24))
    filename: Mapped[str] = mapped_column(String(120))
    registered_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PreCheck(Base):
    __tablename__ = "pre_checks"
    precheck_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    invoice_id: Mapped[str] = mapped_column(String(24), index=True)
    patient_id: Mapped[str] = mapped_column(String(24))
    result: Mapped[str] = mapped_column(String(14))
    findings_json: Mapped[str] = mapped_column(Text, default="[]")
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Claim(Base):
    __tablename__ = "claims"
    claim_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    invoice_id: Mapped[str] = mapped_column(String(24), index=True)
    patient_id: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(10))
    insurer_decision: Mapped[str | None] = mapped_column(String(10), nullable=True)
    insurer_reason_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    precheck_id: Mapped[str] = mapped_column(String(24))
    submitted_by_sub: Mapped[str] = mapped_column(String(64))
    submitted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
