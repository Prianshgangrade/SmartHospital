"""Skill I/O models of AG-005 (06 5.5)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agents.base.models import Citation


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CheckInput(_M):
    prescription_id: str
    patient_id: str | None = None


class WarningOut(_M):
    warning_id: str
    type: Literal["ALLERGY", "INTERACTION", "DOSE_HIGH", "DOSE_LOW", "STOCK"]
    severity: Literal["MAJOR", "MODERATE", "MINOR"]
    drug_id: str
    other_drug_id: str | None = None
    code: str
    source_id: str | None = None
    explanation: str = Field(max_length=300)
    citations: list[Citation] = Field(default_factory=list)
    origin: Literal["pharmacy", "agent"] = "pharmacy"
    explanation_source: Literal["model", "template"] = "template"


class CheckOutput(_M):
    prescription_id: str
    warnings: list[WarningOut]
    highest_severity: Literal["MAJOR", "MODERATE", "MINOR", "NONE"]
    stock_ok: bool
    kb_missing: list[str] = Field(default_factory=list)
    reply: str


class RecordRefIn(_M):
    type: str
    id: str


class WarningTextItem(_M):
    warning_id: str
    explanation: str = Field(max_length=300)
    source_refs: list[RecordRefIn] = Field(min_length=1)


class WarningTexts(_M):
    items: list[WarningTextItem]
