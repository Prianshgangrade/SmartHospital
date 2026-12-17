"""Lab tables."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from common.db import Base, utcnow


class LabOrder(Base):
    __tablename__ = "lab_orders"
    order_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(24), index=True)
    encounter_id: Mapped[str] = mapped_column(String(24))
    doctor_id: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    tests_json: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(10), default="routine")
    status: Mapped[str] = mapped_column(String(20), default="ordered", index=True)
    sample_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    sample_type: Mapped[str | None] = mapped_column(String(10), nullable=True)
    sample_collected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    result_ref: Mapped[str | None] = mapped_column(String(24), nullable=True)
    resulted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    turnaround_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    released_to_patient: Mapped[bool] = mapped_column(Boolean, default=False)
    released_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    released_by_sub: Mapped[str | None] = mapped_column(String(64), nullable=True)
    explanation_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    draft_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    draft_sources_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    draft_created_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ordered_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class LabResult(Base):
    __tablename__ = "lab_results"
    __table_args__ = (UniqueConstraint("order_id", "test_code"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(String(24), index=True)
    test_code: Mapped[str] = mapped_column(String(12))
    value: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(16))
    flag: Mapped[str] = mapped_column(String(14))


class ReferenceRangeRow(Base):
    __tablename__ = "reference_ranges"
    test_code: Mapped[str] = mapped_column(String(12), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    test_group: Mapped[str] = mapped_column(String(20))
    unit: Mapped[str] = mapped_column(String(16))
    specimen: Mapped[str] = mapped_column(String(16), default="blood")
    ref_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    ref_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    critical_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    critical_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CriticalAlert(Base):
    __tablename__ = "critical_alerts"
    __table_args__ = (UniqueConstraint("order_id", "test_code"),)
    alert_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    order_id: Mapped[str] = mapped_column(String(24), index=True)
    patient_id: Mapped[str] = mapped_column(String(24))
    doctor_id: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    test_code: Mapped[str] = mapped_column(String(12))
    flag: Mapped[str] = mapped_column(String(14))
    detected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    status: Mapped[str] = mapped_column(String(14), default="sent", index=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    acknowledged_by_sub: Mapped[str | None] = mapped_column(String(64), nullable=True)
    acknowledged_by_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ack_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    acknowledged_late: Mapped[bool] = mapped_column(Boolean, default=False)
