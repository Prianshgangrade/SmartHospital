"""Concierge skill I/O and dialogue state (06 5.1). ASCII only."""
from __future__ import annotations

from datetime import date as DateType
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DepartmentCode = Literal["GENMED", "DERM", "CARD", "ORTHO", "PAED", "ENT", "GYN", "EMER"]
DEPARTMENTS = {"GENMED": "General Medicine", "DERM": "Dermatology", "CARD": "Cardiology", "ORTHO": "Orthopaedics",
               "PAED": "Paediatrics", "ENT": "ENT", "GYN": "Gynaecology", "EMER": "Emergency"}


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _L(BaseModel):
    model_config = ConfigDict(extra="ignore")


class BookInput(_M):
    message: str = Field(min_length=1, max_length=2000)
    patient_id: str | None = None


class RescheduleInput(BookInput):
    appointment_id: str | None = None


class CancelInput(RescheduleInput):
    pass


class FaqInput(_M):
    message: str = Field(min_length=1, max_length=2000)


class SlotOption(_L):
    slot_id: str
    doctor_id: str | None = None
    doctor_name: str | None = None
    department_id: str | None = None
    department_name: str | None = None
    start: datetime
    end: datetime | None = None


class AppointmentBrief(_L):
    appointment_id: str
    doctor_name: str | None = None
    department_id: str | None = None
    slot_start: datetime | None = None


class PendingConfirmation(_M):
    kind: Literal["booking", "reschedule", "cancel"]
    summary: str
    slot_id: str | None = None
    appointment_id: str | None = None
    options: list[dict] = Field(default_factory=list)
    quoted_ok: bool = False


class ConciergeState(_L):
    skill: Literal["book", "reschedule", "cancel"] | None = None
    phase: Literal["collect", "propose", "confirm"] = "collect"
    department: DepartmentCode | None = None
    date: DateType | None = None
    part_of_day: Literal["morning", "afternoon", "any"] | None = None
    doctor_hint: str | None = None
    reason: str | None = None
    options: list[SlotOption] = Field(default_factory=list)
    appointments: list[AppointmentBrief] = Field(default_factory=list)
    appointment_id: str | None = None
    pending_confirmation: PendingConfirmation | None = None


class SlotPreference(_M):
    department_code: DepartmentCode | None = None
    date: DateType | None = None
    part_of_day: Literal["morning", "afternoon", "any"] | None = None
    doctor_hint: str | None = Field(default=None, max_length=60)
    reason: str | None = Field(default=None, max_length=200)


class FaqAnswer(_M):
    answerable: bool
    answer: str = Field(default="", max_length=900)
    used_source_ids: list[str] = Field(default_factory=list)


class ConciergeOutput(_M):
    reply: str
    phase: Literal["ask_info", "propose", "confirmed", "declined", "no_slots", "no_appointment", "need_patient",
                   "failed"]
    options: list[SlotOption] | None = None
    pending_confirmation: PendingConfirmation | None = None
    appointment: dict | None = None
    reminder_channel: Literal["sms", "email"] | None = None


class FaqOutput(_M):
    reply: str
    answerable: bool
    citations: list[dict] = Field(default_factory=list)
