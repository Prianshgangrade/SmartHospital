"""Envelope models of 06 1.3: AgentRequest -> AgentResult (Pydantic v2, extra=forbid, snake_case)."""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from common.mcp.types import Caller  # noqa: F401  (re-exported)

AGENTS = ("concierge", "triage", "clinical_docs", "lab_results", "pharmacy_safety", "billing_insurance", "operations")


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Turn(_M):
    role: Literal["user", "assistant"]
    text: str


class Preferences(_M):
    language: str | None = None
    reminder_channel: Literal["sms", "email"] | None = None


class KnownValues(_M):
    name_parts: list[str] = Field(default_factory=list)
    staff_name_parts: list[str] = Field(default_factory=list)
    phone: str | None = None
    email: str | None = None
    address: str | None = None


class AgentRequest(_M):
    agent: str
    skill: str
    input: dict[str, Any] = Field(default_factory=dict)
    caller: Caller
    conversation_id: str | None = None
    run_id: str = "RUN-test"
    correlation_id: str = "c-test"
    traceparent: str | None = None
    trigger: Literal["chat", "event", "schedule", "test"] = "test"
    history: list[Turn] = Field(default_factory=list)
    state: dict | None = None
    preferences: Preferences | None = None
    known_values: KnownValues | None = None
    budget_remaining_tokens: int | None = None
    today: date = Field(default_factory=date.today)


class Source(_M):
    kind: Literal["kb", "record", "query"]
    id: str
    title: str | None = None
    url: str | None = None


class Citation(_M):
    source_id: str
    title: str
    url: str


class ApprovalRequest(_M):
    action_kind: Literal["encounter_summary", "discharge_summary", "lab_explanation_release",
                         "pharmacy_warning_decision", "claim_submission", "triage_red_flag_ack"]
    required_role: str
    patient_id: str | None = None
    draft_ref: str
    draft: dict = Field(default_factory=dict)
    allowed_decisions: list[Literal["approve", "reject", "override"]] = Field(default_factory=lambda: ["approve", "reject"])


class Escalation(_M):
    category: str
    matched: list[str]
    message: str


class Block(_M):
    rule: str
    stage: Literal["input", "tool", "output"]
    message: str


class Usage(_M):
    llm_calls: int = 0
    tokens_prompt: int = 0
    tokens_completion: int = 0
    tool_calls: int = 0
    rag_calls: int = 0


class AgentResult(_M):
    run_id: str
    agent: str
    skill: str
    correlation_id: str
    status: Literal["COMPLETED", "ESCALATED", "BLOCKED", "FAILED"]
    result: dict | None = None
    reply: str | None = None
    ai_generated: Literal[True] = True
    disclaimer: str
    sources: list[Source] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    approval_request: ApprovalRequest | None = None
    escalation: Escalation | None = None
    block: Block | None = None
    warnings: list[str] = Field(default_factory=list)
    state: dict | None = None
    usage: Usage = Field(default_factory=Usage)
    error: dict | None = None
    duration_ms: int = 0
