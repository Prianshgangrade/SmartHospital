"""Appointment service tables (04 section 5): appointments, slot_claims (double-booking lock), waiting_list.

Status/enum values are stored in the lowercase API form (02 section 14); channel is stored as the event form
(`portal`) and exposed as `patient` in the REST API.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from common.db import Base, new_id, utcnow


class Appointment(Base):
    __tablename__ = "appointments"
    appointment_id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: new_id("A-"))
    patient_id: Mapped[str] = mapped_column(String(32))
    doctor_id: Mapped[str] = mapped_column(String(32))
    department_id: Mapped[str] = mapped_column(String(32))
    department_code: Mapped[str] = mapped_column(String(32), default="")
    slot_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    slot_start: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    slot_end: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    kind: Mapped[str] = mapped_column(String(10), default="scheduled")  # scheduled|walk_in
    status: Mapped[str] = mapped_column(String(16), default="booked")
    channel: Mapped[str] = mapped_column(String(10))  # agent|portal|reception
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    checked_in_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    consultation_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancel_reason_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    cancelled_by_role: Mapped[str | None] = mapped_column(String(20), nullable=True)
    reschedule_count: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by_sub: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("uq_appointments_patient_slot", "patient_id", "slot_start", unique=True,
              sqlite_where=(status == "booked"), postgresql_where=(status == "booked")),
        Index("ix_appointments_patient", "patient_id", "slot_start"),
        Index("ix_appointments_doctor", "doctor_id", "slot_start"),
        Index("ix_appointments_noshow", "status", "slot_end"),
        Index("ix_appointments_dept", "department_id", "status", "slot_start"),
    )


class SlotClaim(Base):
    """PK (doctor_id, slot_start) IS the unique constraint that prevents double booking (T1)."""
    __tablename__ = "slot_claims"
    doctor_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    slot_start: Mapped[datetime] = mapped_column(DateTime, primary_key=True)
    slot_id: Mapped[str] = mapped_column(String(32))
    appointment_id: Mapped[str] = mapped_column(ForeignKey("appointments.appointment_id"))
    claimed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (UniqueConstraint("slot_id", name="uq_slot_claims_slot"),)


class WaitingEntry(Base):
    __tablename__ = "waiting_list"
    waiting_id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: new_id("WL-"))
    patient_id: Mapped[str] = mapped_column(String(32))
    department_id: Mapped[str] = mapped_column(String(32))
    doctor_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    earliest_date: Mapped[date] = mapped_column(Date)
    latest_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="waiting")
    offers_made: Mapped[int] = mapped_column(Integer, default=0)
    offered_slot_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    offered_slot_start: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    offered_doctor_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    offered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    offer_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("uq_waiting_patient_dept", "patient_id", "department_id", unique=True,
              sqlite_where=(status.in_(["waiting", "offered"])),
              postgresql_where=(status.in_(["waiting", "offered"]))),
        Index("ix_waiting_match", "department_id", "status", "created_at"),
    )
