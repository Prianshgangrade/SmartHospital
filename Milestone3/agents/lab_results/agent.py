"""AG-004 Lab Results Agent (06 5.4). Abnormal flags = deterministic (L1); critical alert = notify_doctor first, no
LLM before it (L3); patient explanation = draft only, doctor approval (L2)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

import guardrails as gr
from agents.base import BaseAgent, SkillOutput, SkillSpec
from agents.base.models import ApprovalRequest
from agents.base.records import Statement, refs_ok, to_guard_statements
from agents.lab_results import rules
from agents.lab_results.models import (
    AbnormalItem,
    CriticalInput,
    CriticalOutput,
    ExplanationStatements,
    ReviewInput,
    ReviewOutput,
)
from common import config
from common.errors import AppError, GuardrailBlocked

AGENT = "lab_results"
PROMPT_DIR = Path(__file__).parent / "prompts"
DOCTOR_LINE = " Your doctor will discuss these results with you."
ALL_NORMAL = "All of your results are within the usual ranges."


def load_step(version: str, skill: str, step: str) -> dict:
    data = yaml.safe_load((PROMPT_DIR / f"{AGENT}_{version}.yaml").read_text(encoding="utf-8"))
    return data["skills"][skill]["steps"][step]


def _fail(res) -> AppError:
    e = res.error
    return AppError(e.message if e else "tool failed", code=e.code if e else "INTERNAL_ERROR")


def _num(v: Any) -> float | None:
    return None if v is None else float(v)


def _check(stm: list[Statement], allowed: set[tuple[str, str]], known: set[str]) -> gr.GuardResult | None:
    """None when every statement is grounded and free of diagnosis/treatment language, else the blocking result."""
    if not refs_ok(stm, allowed):
        return gr.block("ungrounded", "output", AGENT)
    g = gr.grounding_check(to_guard_statements(stm), known, agent=AGENT)
    if g.blocked:
        return g
    for s in stm:
        d = gr.diagnosis_filter(s.text, agent=AGENT)
        if d.blocked:
            return d
    return None


async def review(ctx, order_id: str, patient_id: str | None) -> SkillOutput:
    # (1) results (required)
    rr = await ctx.tool("lab", "get_result", {"order_id": order_id})
    if not rr.ok:
        raise _fail(rr)
    data = rr.data or {}
    pid = data.get("patient_id") or patient_id
    if pid:
        ctx.run_patient_ids.add(pid)
    lines = data.get("results") or []
    result_ids = {f"{order_id}:{ln['test_code']}" for ln in lines}
    ctx.known_refs |= result_ids
    # (2) abnormal set = lab flag not normal, critical first
    flagged = [(ln, str(ln.get("flag", "normal")).upper()) for ln in lines]
    abn = [(ln, f) for ln, f in flagged if f != "NORMAL"]
    abn.sort(key=lambda x: (not rules.is_critical(x[1])))
    items: list[AbnormalItem] = []
    for n, (ln, lab_flag) in enumerate(abn):
        lo, hi, clo, chi = (_num(ln.get(k)) for k in ("ref_low", "ref_high", "critical_low", "critical_high"))
        if n < 5:  # refresh the range with the Lab service (feeds the check)
            rg = await ctx.tool("lab", "get_reference_range", {"test_code": ln["test_code"]})
            if rg.ok and rg.data:
                lo, hi, clo, chi = (_num(rg.data.get(k)) for k in ("ref_low", "ref_high", "critical_low", "critical_high"))
            elif not rg.ok:
                ctx.warnings.append(f"tool_error:get_reference_range:{rg.error.code if rg.error else 'UNKNOWN'}")
            if rules.flag(float(ln["value"]), lo, hi, clo, chi) != lab_flag:
                ctx.warnings.append(f"flag_mismatch:{ln['test_code']}")  # the LAB flag stays in the output
        items.append(AbnormalItem(test_code=ln["test_code"], name=ln.get("name") or ln["test_code"],
                                  value=float(ln["value"]), unit=ln.get("unit") or "", ref_low=lo, ref_high=hi,
                                  flag=lab_flag))
    crit = sum(1 for i in items if rules.is_critical(i.flag))
    result_refs = [{"type": "result", "id": i} for i in sorted(result_ids)]
    # (3) statements
    if not items:
        stm = [Statement(text=ALL_NORMAL, source_refs=result_refs)] if result_refs else []
        allowed = {("result", i) for i in result_ids}
        if stm and (bad := _check(stm, allowed, ctx.known_refs)):
            bad.raise_if_blocked()
    else:
        kb_text = "(none)"
        try:  # (4) knowledge base; the query has test names only, never values
            res = await ctx.retrieve(" ".join(i.name for i in items) + " reference and meaning", doc_types=["lab"])
            from rag.retrieve import render_hit
            kb_text = "\n".join(render_hit(h) for h in res.hits) or "(none)"
        except Exception:  # noqa: BLE001  (KB unavailable: explain from the result lines only)
            ctx.warnings.append("rag_unavailable")
        allowed = {("result", i) for i in result_ids} | {("kb", c.source_id) for c in ctx.citations}
        table = gr.wrap_data("\n".join(
            f"[result:{order_id}:{i.test_code}] test_code={i.test_code}; name={i.name}; flag={i.flag}; value={i.value}; "
            f"unit={i.unit}; range={i.ref_low}-{i.ref_high}" for i in items))
        stm = []
        first_bad: gr.GuardResult | None = None
        for strict in (False, True):
            step = load_step(config.get("ACTIVE_PROMPT_VERSION", "v1"), "review_result", "explain")
            user = step["user"].format_map({"items": table, "kb": kb_text, "strict": (
                "STRICT MODE: use only plain wording such as higher or lower than the usual range; no disease names, "
                "no medicines." if strict else "")})
            got = await ctx.structured(ExplanationStatements, system=step["system"], user=user,
                                       max_tokens=step.get("max_tokens", 1500))
            bad = _check(got.statements, allowed, ctx.known_refs)
            first_bad = first_bad or bad
            if bad is None:
                stm = got.statements
                break
        if not stm:
            (first_bad or gr.block("ungrounded", "output", AGENT)).raise_if_blocked()
    # (5) draft text; saved as a DRAFT only (last step)
    text = " ".join(s.text for s in stm) + DOCTOR_LINE
    sources = [{"title": c.title, "url": c.url} for c in ctx.citations][:10]
    sr = await ctx.tool("lab", "save_explanation_draft", {"order_id": order_id, "text": text, "sources": sources})
    if not sr.ok:
        raise _fail(sr)
    reply = (f"{len(items)} abnormal result(s), {crit} critical. Patient explanation drafted; please review and "
             "release it in your approval queue.")
    out = ReviewOutput(order_id=order_id, abnormal=items, critical_count=crit, explanation_status="EXPLANATION_DRAFTED",
                       explanation_text=text, statements=stm, reply=reply)
    cits = [c.model_dump() for c in ctx.citations]
    return SkillOutput(
        result=out.model_dump(), reply=reply, texts=[text], statements=to_guard_statements(stm),
        approval_request=ApprovalRequest(
            action_kind="lab_explanation_release", required_role="doctor", patient_id=pid, draft_ref=order_id,
            allowed_decisions=["approve", "reject"],
            draft={"order_id": order_id, "text": text, "statements": [s.model_dump() for s in stm], "citations": cits,
                   "abnormal": [{"test_code": i.test_code, "flag": i.flag} for i in items]}))


async def review_result(ctx, inp: ReviewInput) -> SkillOutput:
    return await review(ctx, inp.order_id, inp.patient_id)


async def critical_alert(ctx, inp: CriticalInput) -> SkillOutput:
    # (1) notify the ordering doctor BEFORE any model use (A13)
    nr = await ctx.tool("lab", "notify_doctor", {"alert_id": inp.alert_id})
    if not nr.ok:
        if nr.error and nr.error.code == "INVALID_STATE" and (nr.error.details or {}).get("rule") == "already_acknowledged":
            msg = "The alert was already acknowledged."
            out = CriticalOutput(alert_id=inp.alert_id, notified=False, reply=msg)
            return SkillOutput(result=out.model_dump(), reply=msg)
        raise _fail(nr)
    n = nr.data or {}
    # (2) then the review (explanation draft); any failure here is only a warning
    rv: SkillOutput | None = None
    warnings: list[str] = []
    if gr.check_token_budget(AGENT, ctx.request.budget_remaining_tokens).blocked:
        warnings.append("review_failed:token_budget")
    else:
        try:
            rv = await review(ctx, inp.order_id, inp.patient_id)
        except GuardrailBlocked as e:
            warnings.append(f"review_failed:{(e.details or {}).get('rule', 'blocked')}")
        except AppError as e:
            warnings.append(f"review_failed:{e.code}")
    review_out = ReviewOutput.model_validate(rv.result) if rv else None
    msg = ("The ordering doctor has been notified of the critical result."
           + (" A patient explanation draft is waiting for approval." if rv else ""))
    out = CriticalOutput(alert_id=inp.alert_id, notified=True, notification_id=n.get("notification_id"),
                         notification_status=n.get("status"), already_sent=bool(n.get("already_sent")),
                         review=review_out, reply=msg)
    return SkillOutput(result=out.model_dump(), reply=msg, texts=rv.texts if rv else [],
                       statements=rv.statements if rv else [], approval_request=rv.approval_request if rv else None,
                       warnings=warnings)


class LabResultsAgent(BaseAgent):
    agent = AGENT

    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self.register(SkillSpec("review_result", ReviewInput, review_result, max_tokens=1500))
        self.register(SkillSpec("critical_alert", CriticalInput, critical_alert, max_tokens=1500,
                                llm_budget_check="at_llm"))
