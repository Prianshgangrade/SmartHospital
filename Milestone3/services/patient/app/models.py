"""Patient tables (04 section 3): patients, patient_insurance."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from common.db import Base, utcnow


class Patient(Base):
    __tablename__ = "patients"
    patient_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120))
    name_key: Mapped[str] = mapped_column(String(120), index=True)
    date_of_birth: Mapped[date] = mapped_column(Date, index=True)
    sex: Mapped[str] = mapped_column(String(8))  # female|male|other (API spelling stored)
    phone: Mapped[str] = mapped_column(String(16), index=True)
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    address_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    preferred_channel: Mapped[str] = mapped_column(String(5), default="sms")
    preferred_language: Mapped[str] = mapped_column(String(5), default="en")
    emergency_contacts_json: Mapped[str] = mapped_column(Text, default="[]")
    dup_key: Mapped[str] = mapped_column(String(200), index=True)
    status: Mapped[str] = mapped_column(String(8), default="active")
    consent_data_processing: Mapped[bool] = mapped_column(Boolean, default=True)
    consent_notifications: Mapped[bool] = mapped_column(Boolean, default=True)
    consent_ai_assistance: Mapped[bool] = mapped_column(Boolean, default=True)
    consent_preference_storage: Mapped[bool] = mapped_column(Boolean, default=False)
    consent_updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    consent_updated_by_sub: Mapped[str] = mapped_column(String(64), default="")
    created_by_sub: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PatientInsurance(Base):
    __tablename__ = "patient_insurance"
    patient_id: Mapped[str] = mapped_column(String(32), ForeignKey("patients.patient_id"), primary_key=True)
    insurer: Mapped[str] = mapped_column(String(80))
    policy_id: Mapped[str] = mapped_column(String(40))
    member_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    valid_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    valid_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    sum_insured_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="ACTIVE")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_by_sub: Mapped[str] = mapped_column(String(64), default="")
