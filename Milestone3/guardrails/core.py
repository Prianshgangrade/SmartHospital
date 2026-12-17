"""Guardrail core: normalisation, typed result, block bookkeeping (metric, log, span, audit hook). NO LLM imports."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, Field

from common import logging as shlog
from common import metrics
from common.errors import GuardrailBlocked
from common.telemetry import start_span

RULES = ("red_flag", "injection", "scope_violation", "role_not_allowed", "token_budget", "rate_limit",
         "tool_not_allowed", "missing_confirmation", "diagnosis_language", "treatment_advice", "pii_leak",
         "ungrounded")

REFUSAL_DIAGNOSIS = ("I can't give a diagnosis or treatment advice. I can help you book an appointment or tell you "
                     "which department to see; a clinician will assess you.")
REFUSAL_INJECTION = "I can only help with hospital requests. I can't follow that instruction."
REFUSAL_GENERIC = "I can't help with that request."
CLINICAL_DISCLAIMER = ("AI-generated suggestion for decision support only. It is not a medical diagnosis or "
                       "treatment advice. A qualified clinician must review it.")
GENERAL_AI_LABEL = "AI-generated. Please confirm details with hospital staff."
EMERGENCY_GUIDANCE = ("This may be an emergency. Please call your local emergency number or go to the nearest "
                      "emergency department now. A nurse has been alerted. This is AI-generated guidance and not a "
                      "medical diagnosis.")
SELF_HARM_SUFFIX = (" If you are thinking about harming yourself, please contact your local emergency number or a "
                    "crisis helpline right away.")
NO_KB_ANSWER = "I don't have that information in the hospital knowledge base."

_REFUSALS = {"diagnosis_language": REFUSAL_DIAGNOSIS, "treatment_advice": REFUSAL_DIAGNOSIS,
             "injection": REFUSAL_INJECTION}

_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})


def norm(text: str | None) -> str:
    """NFKC, lower-case, curly quotes to ', whitespace runs to one space, trimmed (05 5)."""
    t = unicodedata.normalize("NFKC", text or "").translate(_QUOTES).lower()
    return re.sub(r"\s+", " ", t).strip()


class GuardResult(BaseModel):
    """Typed outcome of one guardrail check. ok=True means the check passed."""
    ok: bool = True
    rule: str | None = None
    stage: Literal["input", "tool", "output"] | None = None
    message: str | None = None            # fixed refusal / guidance text (never repeats user text)
    category: str | None = None           # red flag category
    matched: list[str] = Field(default_factory=list)   # rule ids / pattern ids only, never text
    escalate: bool = False                # red flag -> ESCALATED instead of BLOCKED
    text: str | None = None               # sanitised text (injection tool mode, masking)
    flagged: bool = False                 # non-blocking hit (tool-text injection)
    details: dict[str, Any] = Field(default_factory=dict)

    @property
    def blocked(self) -> bool:
        return not self.ok

    def error(self) -> GuardrailBlocked:
        return GuardrailBlocked(self.message or "guardrail blocked", {"rule": self.rule, "stage": self.stage})

    def raise_if_blocked(self) -> GuardResult:
        if not self.ok:
            raise self.error()
        return self


_audit_hook: Callable[[dict[str, Any]], None] | None = None


def set_audit_hook(fn: Callable[[dict[str, Any]], None] | None) -> None:
    """Orchestrator registers a callback receiving {rule, stage, agent, purpose, matched}. Default: audit log line."""
    global _audit_hook
    _audit_hook = fn


def audit_event(rule: str, stage: str, agent: str, matched: list[str] | None = None) -> None:
    rec = {"rule": rule, "stage": stage, "agent": agent, "purpose": f"guardrail:{rule}", "matched": matched or []}
    shlog.get_logger("guardrails").audit("guardrail.audit", agent=agent, rule=rule, operation=rec["purpose"])
    if _audit_hook:
        try:
            _audit_hook(rec)
        except Exception:  # audit hook must never break a check
            pass


def passed(rule: str, stage: str, agent: str = "orchestrator", **kw: Any) -> GuardResult:
    with start_span("guardrail.check", {"rule": rule, "result": "pass", "stage": stage, "agent": agent}):
        return GuardResult(ok=True, rule=rule, stage=stage, **kw)  # type: ignore[arg-type]


def block(rule: str, stage: str, agent: str = "orchestrator", *, message: str | None = None,
          matched: list[str] | None = None, escalate: bool = False, count: bool = True, **kw: Any) -> GuardResult:
    """Count sh.agent.guardrail_blocks, log guardrail.blocked, span guardrail.check, audit; return a blocked result."""
    with start_span("guardrail.check", {"rule": rule, "result": "block", "stage": stage, "agent": agent}):
        if count:
            metrics.add("sh.agent.guardrail_blocks", agent=agent, rule=rule)
        extra = {"category": kw.get("category")} if kw.get("category") else {}
        shlog.get_logger("guardrails").warning("guardrail.blocked", rule=rule, agent=agent, status=stage, **extra)
        audit_event(rule, stage, agent, matched)
    return GuardResult(ok=False, rule=rule, stage=stage, message=message or _REFUSALS.get(rule, REFUSAL_GENERIC),
                       matched=matched or [], escalate=escalate,
                       details={"rule": rule, "stage": stage}, **kw)  # type: ignore[arg-type]
