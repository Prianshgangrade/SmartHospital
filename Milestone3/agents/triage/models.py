"""Skill I/O models of AG-002 Triage Assistant (06 5.2)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DepartmentCode = Literal["GENMED", "DERM", "CARD", "ORTHO", "PAED", "ENT", "GYN", "EMER"]
DEPARTMENTS: dict[str, str] = {
    "GENMED": "General Medicine",
    "DERM": "Dermatology",
    "CARD": "Cardiology",
    "ORTHO": "Orthopaedics",
    "PAED": "Paediatrics",
    "ENT": "ENT",
    "GYN": "Gynaecology",
    "EMER": "Emergency",
}
Urgency = Literal["EMERGENCY", "URGENT", "SEMI_URGENT", "ROUTINE"]


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TriageVitals(BaseModel):
    model_config = ConfigDict(extra="ignore")
    temperature_c: float | None = None
    pulse_bpm: int | float | None = None
    systolic_bp: int | float | None = None
    diastolic_bp: int | float | None = None
    spo2_pct: int | float | None = None
    respiratory_rate: int | float | None = None
    # aliases when reading raw service/guardrail payloads
    heart_rate: int | float | None = None
    spo2: int | float | None = None


class TriageInput(_M):
    symptom_text: str = Field(min_length=1, max_length=2000)
    age_years: int | None = Field(default=None, ge=0, le=120)
    sex: Literal["female", "male", "other"] | None = None
    patient_id: str | None = None
    encounter_id: str | None = None
    vitals: TriageVitals | None = None
    save_note: bool = False


class StructuredIntake(_M):
    chief_complaint: str = Field(max_length=200)
    symptoms: list[str] = Field(default_factory=list, max_length=10)
    duration: str | None = Field(default=None, max_length=60)
    onset: Literal["sudden", "gradual", "unknown"] = "unknown"
    severity_1_to_10: int | None = Field(default=None, ge=1, le=10)
    associated_symptoms: list[str] = Field(default_factory=list, max_length=10)
    pregnancy: bool | None = None


class TriageSuggestion(_M):
    """LLM output never includes EMERGENCY (06 5.2)."""
    urgency: Literal["URGENT", "SEMI_URGENT", "ROUTINE"]
    department_code: str
    reasons: list[str] = Field(min_length=1, max_length=4)
    follow_up_questions: list[str] = Field(default_factory=list, max_length=3)


class TriageOutput(_M):
    red_flag: bool
    urgency: Urgency
    department_code: DepartmentCode
    department_name: str
    reasons: list[str] = Field(default_factory=list)
    follow_up_questions: list[str] = Field(default_factory=list)
    intake: StructuredIntake | None = None
    note_saved: bool = False
    note_id: str | None = None
    reply: str
