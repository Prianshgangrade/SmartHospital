"""Pydantic bodies for patient-service (02 section 2). Unknown fields -> 400."""
from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator

PHONE_RE = r"^\+[1-9][0-9]{7,14}$"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Address(Strict):
    line1: str = Field(min_length=1, max_length=200)
    line2: str | None = Field(default=None, max_length=200)
    city: str = Field(min_length=1, max_length=100)
    state: str = Field(min_length=1, max_length=100)
    postal_code: str = Field(min_length=1, max_length=20)


class EmergencyContact(Strict):
    name: str = Field(min_length=1, max_length=120)
    relation: str = Field(min_length=1, max_length=60)
    phone: str = Field(pattern=PHONE_RE)


class ConsentIn(Strict):
    data_processing: bool
    notifications: bool = True
    ai_assistance: bool = True
    preference_storage: bool = False


class InsuranceIn(Strict):
    provider: str = Field(min_length=1, max_length=80)
    policy_number: str = Field(min_length=1, max_length=40)
    member_id: str | None = Field(default=None, max_length=40)
    valid_to: date | None = None


class PatientCreate(Strict):
    full_name: str = Field(min_length=2, max_length=120)
    date_of_birth: date
    sex: str = Field(pattern="^(female|male|other)$")
    phone: str = Field(pattern=PHONE_RE)
    email: str | None = Field(default=None, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    address: Address | None = None
    preferred_channel: str = Field(default="sms", pattern="^(sms|email)$")
    preferred_language: str = Field(default="en", pattern="^[a-z]{2}$")
    emergency_contacts: list[EmergencyContact] = Field(default_factory=list, max_length=3)
    consent: ConsentIn
    insurance: InsuranceIn | None = None
    force_create: bool = False

    @field_validator("date_of_birth")
    @classmethod
    def _past(cls, v: date) -> date:
        if v >= date.today():
            raise ValueError("must be in the past")
        return v


class DuplicateCheckIn(Strict):
    full_name: str = Field(min_length=2, max_length=120)
    date_of_birth: date
    phone: str = Field(pattern=PHONE_RE)


class PatientUpdate(Strict):
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    date_of_birth: date | None = None
    sex: str | None = Field(default=None, pattern="^(female|male|other)$")
    phone: str | None = Field(default=None, pattern=PHONE_RE)
    email: str | None = Field(default=None, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    address: Address | None = None
    preferred_channel: str | None = Field(default=None, pattern="^(sms|email)$")
    preferred_language: str | None = Field(default=None, pattern="^[a-z]{2}$")
    emergency_contacts: list[EmergencyContact] | None = Field(default=None, max_length=3)
    status: str | None = Field(default=None, pattern="^(active|inactive)$")


class ConsentUpdate(Strict):
    data_processing: bool | None = None
    notifications: bool | None = None
    ai_assistance: bool | None = None
    preference_storage: bool | None = None
