"""Request bodies (extra=forbid -> 400 VALIDATION_ERROR)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _B(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EncounterIn(_B):
    patient_id: str = Field(min_length=1, max_length=24)
    type: Literal["opd", "ipd", "emergency"] = "opd"
    appointment_id: str | None = Field(None, max_length=24)
    admission_id: str | None = Field(None, max_length=24)
    chief_complaint: str | None = Field(None, max_length=500)


class VitalsIn(_B):
    temperature_c: float = Field(ge=30, le=45)
    pulse_bpm: int = Field(ge=20, le=250)
    systolic_bp: int = Field(ge=40, le=300)
    diastolic_bp: int = Field(ge=20, le=200)
    spo2_pct: int = Field(ge=50, le=100)
    respiratory_rate: int = Field(ge=4, le=80)
    weight_kg: float | None = Field(None, gt=0, le=500)
    height_cm: float | None = Field(None, gt=0, le=300)


class NoteIn(_B):
    kind: Literal["progress", "assessment", "plan", "nursing", "triage"]
    text: str = Field(min_length=1, max_length=2000)


class AmendIn(_B):
    text: str = Field(min_length=1, max_length=2000)
    reason: str = Field(min_length=1, max_length=200)


class DiagnosisIn(_B):
    code: str = Field(min_length=1, max_length=10)
    label: str = Field(min_length=1, max_length=200)
    type: Literal["primary", "secondary"] = "primary"


class AllergyIn(_B):
    substance: str = Field(min_length=1, max_length=100)
    drug_class: str | None = Field(None, max_length=40)
    reaction: str = Field(min_length=1, max_length=200)
    severity: Literal["mild", "moderate", "severe"]


class AllergyUpdate(_B):
    status: Literal["active", "inactive"] | None = None
    severity: Literal["mild", "moderate", "severe"] | None = None
    reaction: str | None = Field(None, min_length=1, max_length=200)


class OrderIn(_B):
    tests: list[str] = Field(min_length=1, max_length=10)
    priority: Literal["routine", "urgent", "stat"] = "routine"


class RxItem(_B):
    drug_id: str = Field(min_length=1, max_length=24)
    drug_name: str = Field(min_length=1, max_length=100)
    dose_mg: float = Field(gt=0)
    frequency_per_day: int = Field(ge=1, le=8)
    days: int = Field(ge=1, le=90)
    quantity: int = Field(gt=0)


class RxIn(_B):
    encounter_id: str
    items: list[RxItem] = Field(min_length=1, max_length=10)


class CloseIn(_B):
    summary_draft_id: str | None = None


class Statement(_B):
    text: str
    source_refs: list[dict] = Field(default_factory=list)


class DraftIn(_B):
    kind: Literal["encounter_summary", "discharge_summary"]
    text: str = Field(min_length=1, max_length=8000)
    statements: list[Statement] = Field(default_factory=list)


class ApproveIn(_B):
    edited_text: str | None = Field(None, min_length=1, max_length=8000)
