"""Skill I/O models of AG-003 (06 5.3)."""
from typing import Literal

from pydantic import Field

from agents.base.records import _M, Statement


class SummaryInput(_M):
    encounter_id: str
    patient_id: str | None = None
    admission_id: str | None = None


class SummaryStatements(_M):
    statements: list[Statement] = Field(min_length=3, max_length=25)


class DraftOutput(_M):
    draft_id: str | None = None
    kind: Literal["encounter_summary", "discharge_summary"]
    encounter_id: str
    text: str
    statements: list[Statement] = Field(default_factory=list)
    record_count: int = 0
    reply: str
