"""bed_ward tables: wards, beds, admissions, bed_transfers. One patient per bed = partial unique index."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from common.db import Base, new_id, utcnow


def new_key(prefix: str) -> str:
    return f"{prefix}-{new_id()[:10].upper()}"


class Ward(Base):
    __tablename__ = "wards"
    ward_id: Mapped[str] = mapped_column(String(20), primary_key=True, default=lambda: new_key("W"))
    code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    ward_type: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Bed(Base):
    __tablename__ = "beds"
    bed_id: Mapped[str] = mapped_column(String(20), primary_key=True, default=lambda: new_key("B"))
    ward_id: Mapped[str] = mapped_column(ForeignKey("wards.ward_id"), index=True)
    label: Mapped[str] = mapped_column(String(40), unique=True)
    status: Mapped[str] = mapped_column(String(12), default="available")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Admission(Base):
    __tablename__ = "admissions"
    admission_id: Mapped[str] = mapped_column(String(20), primary_key=True, default=lambda: new_key("ADM"))
    patient_id: Mapped[str] = mapped_column(String(32), index=True)
    bed_id: Mapped[str] = mapped_column(ForeignKey("beds.bed_id"))
    ward_id: Mapped[str] = mapped_column(String(20))
    encounter_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    admitting_doctor_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="admitted")
    admitted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    discharged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    discharge_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    __table_args__ = (
        # one patient per bed / one active admission per patient (race -> IntegrityError)
        Index("uq_adm_active_bed", "bed_id", unique=True, sqlite_where=text("status = 'admitted'"),
              postgresql_where=text("status = 'admitted'")),
        Index("uq_adm_active_patient", "patient_id", unique=True, sqlite_where=text("status = 'admitted'"),
              postgresql_where=text("status = 'admitted'")),
    )


class BedTransfer(Base):
    __tablename__ = "bed_transfers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    admission_id: Mapped[str] = mapped_column(ForeignKey("admissions.admission_id"), index=True)
    from_bed_id: Mapped[str] = mapped_column(String(20))
    to_bed_id: Mapped[str] = mapped_column(String(20))
    from_ward_id: Mapped[str] = mapped_column(String(20))
    to_ward_id: Mapped[str] = mapped_column(String(20))
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    reason: Mapped[str | None] = mapped_column(String(2000), nullable=True)
