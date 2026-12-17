"""notification tables: notification_templates, notifications, scheduled_notifications, appointment_marks."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from common.db import Base, new_id, utcnow


def new_ntf_id() -> str:
    return f"NTF-{new_id()[:10].upper()}"


class Template(Base):
    __tablename__ = "notification_templates"
    template_code: Mapped[str] = mapped_column(String(48), primary_key=True)
    channel: Mapped[str] = mapped_column(String(8), default="any")  # sms|email|any
    subject: Mapped[str | None] = mapped_column(String(200), nullable=True)
    body: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Notification(Base):
    __tablename__ = "notifications"
    notification_id: Mapped[str] = mapped_column(String(20), primary_key=True, default=new_ntf_id)
    idempotency_key: Mapped[str] = mapped_column(String(100), unique=True)
    recipient_type: Mapped[str] = mapped_column(String(8))  # patient|doctor|role
    recipient_ref: Mapped[str] = mapped_column(String(64), index=True)
    channel: Mapped[str | None] = mapped_column(String(8), nullable=True)  # resolved sms|email
    channel_pref: Mapped[str] = mapped_column(String(8), default="auto")
    template_code: Mapped[str] = mapped_column(String(48))
    urgency: Mapped[str] = mapped_column(String(8), default="normal")
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    skip_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    related_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    related_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    params_json: Mapped[str] = mapped_column(Text, default="{}")
    rendered_subject: Mapped[str | None] = mapped_column(String(300), nullable=True)
    rendered_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)


class ScheduledNotification(Base):
    __tablename__ = "scheduled_notifications"
    __table_args__ = (UniqueConstraint("appointment_id", "kind", "slot_start"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    appointment_id: Mapped[str] = mapped_column(String(32), index=True)
    patient_id: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(16))  # reminder_24h|reminder_2h
    slot_start: Mapped[datetime] = mapped_column(DateTime)
    send_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending|sent|failed|cancelled
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    notification_id: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class AppointmentMark(Base):
    """Ordering guard: newest applied event per appointment (stale events are ignored)."""
    __tablename__ = "appointment_marks"
    appointment_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    last_event_at: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(12))  # booked|cancelled
