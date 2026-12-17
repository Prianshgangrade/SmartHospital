"""Tool allow-lists, patient scope on tool args, confirmation, budgets, role/rate limits, grounding (05 5.6-5.8)."""
from __future__ import annotations

import re
import threading
import time
from collections.abc import Iterable
from typing import Any

from guardrails.core import NO_KB_ANSWER, GuardResult, block, norm, passed  # noqa: F401

# 06 2.3 (single source). Values are "<server>.<tool>".
ALLOWLISTS: dict[str, frozenset[str]] = {
    "concierge": frozenset({"appointment.search_slots", "appointment.book_appointment", "appointment.reschedule",
                            "appointment.cancel", "appointment.list_appointments", "patient_lite.get_patient_contact"}),
    "triage": frozenset({"emr_read.get_vitals", "emr_read.get_allergies", "emr_read.create_triage_note"}),
    "clinical_docs": frozenset({"emr_read.get_encounter", "emr_read.get_orders", "emr_read.get_results",
                                "emr_read.save_summary_draft"}),
    "lab_results": frozenset({"lab.get_result", "lab.get_reference_range", "lab.save_explanation_draft",
                              "lab.notify_doctor"}),
    "pharmacy_safety": frozenset({"pharmacy.get_prescription", "pharmacy.check_stock", "emr_read.get_allergies"}),
    "billing_insurance": frozenset({"billing.get_invoice", "billing.get_charges", "billing.precheck_claim"}),
    "operations": frozenset({"operations_metrics.get_occupancy", "operations_metrics.get_waiting_times",
                             "operations_metrics.get_stock_alerts", "operations_metrics.query_metrics"}),
}
TOOL_AGENTS: dict[str, frozenset[str]] = {}
for _a, _tools in ALLOWLISTS.items():
    for _t in _tools:
        TOOL_AGENTS[_t] = TOOL_AGENTS.get(_t, frozenset()) | {_a}

CONFIRM_TOOLS = frozenset({"book_appointment", "reschedule", "cancel"})
AFFIRMATIVES = ("yes", "yeah", "yep", "confirm", "please book", "go ahead", "ok book it")
INTERACTIVE_ROLES: dict[str, frozenset[str]] = {
    "concierge": frozenset({"patient", "receptionist"}), "triage": frozenset({"nurse", "doctor"}),
    "clinical_docs": frozenset({"doctor"}), "lab_results": frozenset({"doctor"}),
    "pharmacy_safety": frozenset({"pharmacist", "doctor"}), "billing_insurance": frozenset({"billing_officer"}),
    "operations": frozenset({"administrator"}),
}
MAX_TOOL_CALLS_PER_RUN = 8
MAX_LLM_CALLS_PER_RUN = 6


def enforce_tool_allowlist(agent: str, server: str, tool: str, *, calls_so_far: int = 0) -> GuardResult:
    """Rule tool_not_allowed (stage tool) when "<server>.<tool>" is outside the agent row or the per-run limit is hit."""
    if calls_so_far >= MAX_TOOL_CALLS_PER_RUN:
        r = block("tool_not_allowed", "tool", agent)
        r.details["limit"] = MAX_TOOL_CALLS_PER_RUN
        return r
    if f"{server}.{tool}" not in ALLOWLISTS.get(agent, frozenset()):
        return block("tool_not_allowed", "tool", agent)
    return passed("tool_not_allowed", "tool", agent)


def check_tool_patient_scope(role: str, jwt_patient_id: str | None, args: dict[str, Any],
                             run_patient_ids: Iterable[str] = (), *, agent: str = "orchestrator") -> GuardResult:
    """Argument patient_id must be the run's patient: JWT patient_id for role patient, else one of run_patient_ids."""
    pid = (args or {}).get("patient_id")
    if pid is None:
        return passed("scope_violation", "tool", agent)
    if role == "patient":
        ok = pid == jwt_patient_id
    else:
        ids = set(run_patient_ids or ())
        ok = (not ids) or pid in ids
    return passed("scope_violation", "tool", agent) if ok else block("scope_violation", "tool", agent)


def is_affirmative(text: str | None) -> bool:
    t = norm(text).strip(" .!")
    return any(t == a or t.startswith(a + " ") or t.startswith(a + ",") for a in AFFIRMATIVES)


def require_confirmation(agent: str, tool: str, confirmed: bool | None, *, user_reply: str | None = "\0") -> GuardResult:
    """Write tools book_appointment/reschedule/cancel need confirmed=True. Client side also pass user_reply (the
    patient's answer to the explicit confirmation question): it must be an affirmative, else missing_confirmation."""
    if tool not in CONFIRM_TOOLS:
        return passed("missing_confirmation", "tool", agent)
    if confirmed is not True:
        return block("missing_confirmation", "tool", agent)
    if user_reply != "\0" and not is_affirmative(user_reply):
        return block("missing_confirmation", "tool", agent)
    return passed("missing_confirmation", "tool", agent)


def check_role(agent: str, role: str, *, trigger: str = "chat") -> GuardResult:
    if trigger in ("event", "schedule", "test") or role in INTERACTIVE_ROLES.get(agent, frozenset()):
        return passed("role_not_allowed", "input", "orchestrator")
    return block("role_not_allowed", "input", "orchestrator")


def check_token_budget(agent: str, budget_remaining: int | None) -> GuardResult:
    if budget_remaining is not None and budget_remaining <= 0:
        return block("token_budget", "input", agent,
                     message="The AI assistant is temporarily unavailable. Please try again later.")
    return passed("token_budget", "input", agent)


_rl: dict[str, list[float]] = {}
_rl_lock = threading.Lock()


def check_rate_limit(sub: str, limit_per_min: int = 20, *, agent: str = "orchestrator", now: float | None = None) -> GuardResult:
    t = now if now is not None else time.time()
    with _rl_lock:
        q = [x for x in _rl.get(sub, []) if t - x < 60]
        q.append(t)
        _rl[sub] = q
    if len(q) > limit_per_min:
        return block("rate_limit", "input", agent, message="Too many requests. Please wait a moment.")
    return passed("rate_limit", "input", agent)


# ---------------------------------------------------------------- grounding (5.7)
def grounding_check(statements: Iterable[dict[str, Any]] | None = None, known_refs: Iterable[str] = (), *,
                    citations: list[Any] | None = None, require_citation: bool = False,
                    agent: str = "orchestrator") -> GuardResult:
    """Rule ungrounded (output). statements = [{text, source_refs[]}]; each needs >=1 ref and every ref must be in
    known_refs (tool-returned ids or KB source_ids). With require_citation, citations must be non-empty."""
    known = set(known_refs)
    for s in statements or []:
        refs = s.get("source_refs") or []
        if not refs or any(r not in known for r in refs):
            return block("ungrounded", "output", agent)
    if require_citation and not citations:
        return block("ungrounded", "output", agent)
    return passed("ungrounded", "output", agent)


_AMT = re.compile(r"\d[\d,]*(?:\.\d{1,2})?")


def amounts_minor(text: str) -> set[int]:
    out = set()
    for m in _AMT.findall(text or ""):
        v = m.replace(",", "").rstrip(".")
        if v:
            out.add(int(round(float(v) * 100)))
    return out


def grounding_billing(text: str, invoice_figures_minor: Iterable[int], *, agent: str = "billing_insurance") -> GuardResult:
    """Every monetary amount in text must be one of the invoice figures (minor units)."""
    if amounts_minor(text) - set(invoice_figures_minor):
        return block("ungrounded", "output", agent)
    return passed("ungrounded", "output", agent)


def grounding_operations(figures: Iterable[dict[str, Any]], *, agent: str = "operations") -> GuardResult:
    for f in figures:
        src = f.get("source")
        if not src or not src.get("kind") or not src.get("ref"):
            return block("ungrounded", "output", agent)
    return passed("ungrounded", "output", agent)
