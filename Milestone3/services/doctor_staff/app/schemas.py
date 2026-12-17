"""Pydantic bodies for doctor-staff-service (02 section 3)."""
from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DepartmentCreate(Strict):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)


class DepartmentUpdate(Strict):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    active: bool | None = None


class DoctorCreate(Strict):
    full_name: str = Field(min_length=2, max_length=120)
    department_id: str
    specialty: str = Field(min_length=1, max_length=100)
    slot_minutes: int = Field(default=30, ge=10, le=60)
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, pattern=r"^\+[1-9][0-9]{7,14}$")
    user_sub: str | None = None


class DoctorUpdate(Strict):
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    department_id: str | None = None
    specialty: str | None = Field(default=None, min_length=1, max_length=100)
    slot_minutes: int | None = Field(default=None, ge=10, le=60)
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, pattern=r"^\+[1-9][0-9]{7,14}$")
    user_sub: str | None = None
    active: bool | None = None


class Window(Strict):
    weekday: int = Field(ge=0, le=6)
    start: str = Field(pattern=r"^[0-9]{2}:[0-9]{2}$")
    end: str = Field(pattern=r"^[0-9]{2}:[0-9]{2}$")


class AvailabilityIn(Strict):
    windows: list[Window] = Field(max_length=100)


class GenerateIn(Strict):
    doctor_id: str | None = None
    from_: date = Field(alias="from")
    to: date

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class SlotCreate(Strict):
    doctor_id: str
    start: datetime
    end: datetime


class BlockIn(Strict):
    reason: str = Field(min_length=1, max_length=200)
