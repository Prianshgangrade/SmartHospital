"""Skill I/O models of AG-004 (06 5.4)."""
from typing import Literal

from pydantic import Field

from agents.base.records import _M, Statement

Flag = Literal["LOW", "HIGH", "CRITICAL_LOW", "CRITICAL_HIGH"]


class ReviewInput(_M):
    order_id: str
    patient_id: str | None = None
    trigger_event: Literal["LabResultReady", "manual"] = "manual"


class CriticalInput(_M):
    alert_id: str
    order_id: str
    patient_id: str | None = None
    test_code: str | None = None
    direction: Literal["high", "low"] | None = None


class AbnormalItem(_M):
    test_code: str
    name: str
    value: float
    unit: str
    ref_low: float | None = None
    ref_high: float | None = None
    flag: Flag


class ExplanationStatements(_M):
    statements: list[Statement] = Field(min_length=1, max_length=12)


class ReviewOutput(_M):
    order_id: str
    abnormal: list[AbnormalItem] = Field(default_factory=list)
    critical_count: int = 0
    explanation_status: Literal["EXPLANATION_DRAFTED", "NOT_DRAFTED"] = "NOT_DRAFTED"
    explanation_text: str | None = None
    statements: list[Statement] = Field(default_factory=list)
    reply: str


class CriticalOutput(_M):
    alert_id: str
    notified: bool
    notification_id: str | None = None
    notification_status: str | None = None
    already_sent: bool = False
    review: ReviewOutput | None = None
    reply: str
