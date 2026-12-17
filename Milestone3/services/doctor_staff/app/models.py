"""Doctor-staff tables (04 section 4): departments, doctors, doctor_availability, slots."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from common.db import Base, utcnow


class Department(Base):
    __tablename__ = "departments"
    department_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Doctor(Base):
    __tablename__ = "doctors"
    doctor_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_sub: Mapped[str | None] = mapped_column(String(32), nullable=True, unique=True)
    full_name: Mapped[str] = mapped_column(String(120))
    department_id: Mapped[str] = mapped_column(String(32), ForeignKey("departments.department_id"))
    specialty: Mapped[str] = mapped_column(String(100))
    slot_minutes: Mapped[int] = mapped_column(Integer, default=30)
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(16), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    __table_args__ = (Index("ix_doctors_department", "department_id", "active"),)


class DoctorAvailability(Base):
    __tablename__ = "doctor_availability"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    doctor_id: Mapped[str] = mapped_column(String(32), ForeignKey("doctors.doctor_id", ondelete="CASCADE"))
    weekday: Mapped[int] = mapped_column(Integer)
    start_local: Mapped[str] = mapped_column(String(5))
    end_local: Mapped[str] = mapped_column(String(5))

    __table_args__ = (UniqueConstraint("doctor_id", "weekday", "start_local"),)


class Slot(Base):
    __tablename__ = "slots"
    slot_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    doctor_id: Mapped[str] = mapped_column(String(32), ForeignKey("doctors.doctor_id"))
    start_at: Mapped[datetime] = mapped_column(DateTime)
    end_at: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(8), default="free")  # free|booked|blocked (API spelling)
    block_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    __table_args__ = (UniqueConstraint("doctor_id", "start_at", name="uq_slots_doctor_start"),
                      Index("ix_slots_search", "status", "start_at"))
