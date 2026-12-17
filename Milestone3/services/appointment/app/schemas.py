"""Pydantic request bodies (extra=forbid) and response serialisers for the appointment API (02 section 4)."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class BookIn(_Body):
    patient_id: str = Field(min_length=1, max_length=32)
    slot_id: str = Field(min_length=1, max_length=32)
    reason: str | None = Field(default=None, max_length=200)


class RescheduleIn(_Body):
    slot_id: str = Field(min_length=1, max_length=32)
    version: int | None = None


class CancelIn(_Body):
    reason: str | None = Field(default=None, max_length=200)


class WalkInIn(_Body):
    patient_id: str = Field(min_length=1, max_length=32)
    department_id: str = Field(min_length=1, max_length=32)
    doctor_id: str = Field(min_length=1, max_length=32)
    reason: str | None = Field(default=None, max_length=200)


class WaitingIn(_Body):
    patient_id: str = Field(min_length=1, max_length=32)
    department_id: str = Field(min_length=1, max_length=32)
    doctor_id: str | None = Field(default=None, max_length=32)
    from_date: date
    to_date: date


def ts(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


API_CHANNEL = {"portal": "patient", "reception": "reception", "agent": "agent"}


def appointment_out(a: Any) -> dict:
    return {
        "appointment_id": a.appointment_id, "patient_id": a.patient_id, "doctor_id": a.doctor_id,
        "department_id": a.department_id, "slot_id": a.slot_id, "slot_start": ts(a.slot_start),
        "slot_end": ts(a.slot_end), "type": a.kind, "status": a.status,
        "channel": API_CHANNEL.get(a.channel, a.channel), "reason": a.reason, "check_in_at": ts(a.checked_in_at),
        "consult_started_at": ts(a.consultation_started_at), "completed_at": ts(a.completed_at),
        "cancelled_at": ts(a.cancelled_at), "cancel_reason": a.cancel_reason, "created_at": ts(a.created_at),
        "version": a.version,
    }


def waiting_out(w: Any) -> dict:
    return {
        "waiting_id": w.waiting_id, "patient_id": w.patient_id, "department_id": w.department_id,
        "doctor_id": w.doctor_id, "from_date": w.earliest_date.isoformat(), "to_date": w.latest_date.isoformat(),
        "status": w.status, "offered_slot_id": w.offered_slot_id, "offer_expires_at": ts(w.offer_expires_at),
        "created_at": ts(w.created_at),
    }
