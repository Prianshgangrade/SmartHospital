"""Skill I/O models of AG-006 (06 5.6)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agents.base.models import Citation


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PrecheckInput(_M):
    invoice_id: str
    patient_id: str | None = None


class ExplainInput(_M):
    invoice_id: str
    patient_id: str | None = None


class FindingOut(_M):
    rule_id: str
    severity: Literal["BLOCKER", "WARNING"]
    message: str
    detail: dict | None = None
    source_ref: str | None = None
    kb_citation: Citation | None = None


class Anomaly(_M):
    code: Literal["TOTAL_MISMATCH", "LINE_CHARGE_MISMATCH"]
    detail: str


class LineExplanation(_M):
    line_no: int
    text: str = Field(max_length=200)


class BillingOutput(_M):
    invoice_id: str
    invoice_total_minor: int
    findings: list[FindingOut] = Field(default_factory=list)
    precheck_result: Literal["PRECHECKED_OK", "PRECHECKED_ISSUES"] | None = None
    precheck_ref: str | None = None
    anomalies: list[Anomaly] = Field(default_factory=list)
    explanation: str = Field(max_length=1500)
    line_explanations: list[LineExplanation] = Field(default_factory=list)
    explanation_source: Literal["model", "template"] = "template"
    claim_ready: bool = False
    reply: str


class BillExplanation(_M):
    """Model step explain_bill output."""
    summary: str = Field(max_length=600)
    line_explanations: list[LineExplanation] = Field(default_factory=list)
    findings_explanation: str | None = Field(default=None, max_length=600)
