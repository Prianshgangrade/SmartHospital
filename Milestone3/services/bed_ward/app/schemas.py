"""Request bodies (extra=forbid, strict)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

WardType = Literal["general", "icu", "paediatric", "maternity", "emergency", "private"]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class WardIn(_In):
    name: str = Field(min_length=1, max_length=100)
    ward_type: WardType


class BedIn(_In):
    ward_id: str = Field(min_length=1, max_length=20)
    label: str = Field(min_length=1, max_length=40)


class BedUpdate(_In):
    status: Literal["available", "cleaning", "maintenance"] | None = None
    label: str | None = Field(default=None, min_length=1, max_length=40)


class AdmissionIn(_In):
    patient_id: str = Field(min_length=1, max_length=32)
    bed_id: str = Field(min_length=1, max_length=20)
    encounter_id: str | None = Field(default=None, max_length=32)
    admitting_doctor_id: str | None = Field(default=None, max_length=32)


class TransferIn(_In):
    to_bed_id: str = Field(min_length=1, max_length=20)
    reason: str | None = Field(default=None, max_length=2000)


class DischargeIn(_In):
    discharge_type: Literal["routine", "against_advice", "referred"] = "routine"


class CancelIn(_In):
    reason: str = Field(min_length=1, max_length=2000)
