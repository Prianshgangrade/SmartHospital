"""Pharmacy tables (04 section 8, simplified)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from common.db import Base, utcnow


class Drug(Base):
    __tablename__ = "drugs"
    drug_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    form: Mapped[str] = mapped_column(String(20), default="tablet")
    strength: Mapped[str] = mapped_column(String(40), default="")
    drug_class: Mapped[str] = mapped_column(String(16), default="other")  # category
    allergy_classes_json: Mapped[str] = mapped_column(Text, default="[]")
    unit: Mapped[str] = mapped_column(String(20), default="tablet")
    unit_price_minor: Mapped[int] = mapped_column(Integer, default=0)
    dose_min_mg: Mapped[float] = mapped_column(Float, default=0)
    dose_max_mg: Mapped[float] = mapped_column(Float, default=0)
    max_daily_mg: Mapped[float] = mapped_column(Float, default=0)
    dose_source_id: Mapped[str] = mapped_column(String(32), default="kb-di-008")
    active: Mapped[bool] = mapped_column(default=True)


class DrugInteraction(Base):
    __tablename__ = "drug_interactions"
    __table_args__ = (UniqueConstraint("drug_a_id", "drug_b_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    drug_a_id: Mapped[str] = mapped_column(String(24))
    drug_b_id: Mapped[str] = mapped_column(String(24))
    severity: Mapped[str] = mapped_column(String(8))
    source_id: Mapped[str] = mapped_column(String(32))
    code: Mapped[str] = mapped_column(String(32))


class Stock(Base):
    __tablename__ = "stock"
    drug_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    on_hand: Mapped[int] = mapped_column(Integer, default=0)
    reorder_level: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class StockMovement(Base):
    __tablename__ = "stock_movements"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    drug_id: Mapped[str] = mapped_column(String(24))
    delta: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(40))
    ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PharmacyRx(Base):
    __tablename__ = "queue_items"
    prescription_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(24), index=True)
    doctor_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    encounter_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="pending_verification")
    decision: Mapped[str | None] = mapped_column(String(12), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    warning_refs_json: Mapped[str] = mapped_column(Text, default="[]")
    warnings_json: Mapped[str] = mapped_column(Text, default="[]")
    decided_by_sub: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_by_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    via: Mapped[str | None] = mapped_column(String(32), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class RxItem(Base):
    __tablename__ = "queue_item_lines"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    prescription_id: Mapped[str] = mapped_column(String(24), ForeignKey("queue_items.prescription_id"), index=True)
    drug_id: Mapped[str] = mapped_column(String(24))
    dose_mg: Mapped[float] = mapped_column(Float)
    frequency_per_day: Mapped[int] = mapped_column(Integer)
    days: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[int] = mapped_column(Integer)


class Dispense(Base):
    __tablename__ = "dispenses"
    dispense_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    prescription_id: Mapped[str] = mapped_column(String(24), index=True)
    patient_id: Mapped[str] = mapped_column(String(24))
    dispensed_by_sub: Mapped[str] = mapped_column(String(64))
    dispensed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class DispenseItem(Base):
    __tablename__ = "dispense_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dispense_id: Mapped[str] = mapped_column(String(24), ForeignKey("dispenses.dispense_id"), index=True)
    drug_id: Mapped[str] = mapped_column(String(24))
    quantity: Mapped[int] = mapped_column(Integer)
