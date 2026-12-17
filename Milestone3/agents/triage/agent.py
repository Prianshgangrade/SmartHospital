"""AG-002 Triage Assistant Agent (06 5.2).

Red-flag checks (text + structured vitals + age) ALWAYS run before any model call or note write.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

import guardrails as gr
from agents.base import BaseAgent, SkillOutput, SkillSpec
from agents.base.models import AgentRequest, ApprovalRequest, Caller, Escalation
from agents.triage.models import (
    DEPARTMENTS,
    StructuredIntake,
    TriageInput,
    TriageOutput,
    TriageSuggestion,
    TriageVitals,
)
from common import config
from common.mcp import HttpToolClient
from rag.retrieve import render_hit

AGENT = "triage"
PROMPT_DIR = Path(__file__).parent / "prompts"


def load_step(version: str, skill: str, step: str) -> dict:
    data = yaml.safe_load((PROMPT_DIR / f"{AGENT}_{version}.yaml").read_text(encoding="utf-8"))
    return data["skills"][skill]["steps"][step]


def _version() -> str:
    return str(config.get("ACTIVE_PROMPT_VERSION", "v1") or "v1")


def _rf_vitals(v: TriageVitals | dict | None) -> dict[str, Any] | None:
    if v is None:
        return None
    d = v.model_dump() if isinstance(v, TriageVitals) else dict(v)
    return {
        "temperature_c": d.get("temperature_c"),
        "heart_rate": d.get("pulse_bpm") if d.get("pulse_bpm") is not None else d.get("heart_rate"),
        "systolic_bp": d.get("systolic_bp"),
        "diastolic_bp": d.get("diastolic_bp"),
        "spo2": d.get("spo2_pct") if d.get("spo2_pct") is not None else d.get("spo2"),
        "respiratory_rate": d.get("respiratory_rate"),
    }


def _items(data: Any) -> list[dict]:
    return (data.get("items") or []) if isinstance(data, dict) else (data or [])


async def _fetch_vitals(ctx, patient_id: str) -> TriageVitals | None:
    res = await ctx.tool("emr_read", "get_vitals", {"patient_id": patient_id, "limit": 1})
    if not res.ok:
        ctx.warnings.append(f"tool_error:get_vitals:{res.error.code if res.error else 'UNKNOWN'}")
        return None
    items = _items(res.data)
    if not items:
        return None
    return TriageVitals.model_validate(items[0])


def _escalation_output(rf: gr.GuardResult, patient_id: str | None) -> SkillOutput:
    msg = rf.message or gr.EMERGENCY_GUIDANCE
    cat = rf.category or "red_flag"
    out = TriageOutput(
        red_flag=True,
        urgency="EMERGENCY",
        department_code="EMER",
        department_name=DEPARTMENTS["EMER"],
        reasons=[],
        follow_up_questions=[],
        intake=None,
        note_saved=False,
        note_id=None,
        reply=msg,
    )
    return SkillOutput(
        result=out.model_dump(),
        reply=msg,
        escalation=Escalation(category=cat, matched=rf.matched, message=msg),
        approval_request=ApprovalRequest(
            action_kind="triage_red_flag_ack",
            required_role="nurse",
            patient_id=patient_id,
            draft_ref=",".join(rf.matched),
            draft={"category": cat, "matched": rf.matched, "patient_id": patient_id},
            allowed_decisions=["approve", "reject"],
        ),
    )


async def triage_skill(ctx, inp: TriageInput) -> SkillOutput:
    vitals = inp.vitals
    if vitals is None and inp.patient_id:
        vitals = await _fetch_vitals(ctx, inp.patient_id)
    rf = gr.red_flag_check(
        inp.symptom_text,
        vitals=_rf_vitals(vitals),
        age_years=float(inp.age_years) if inp.age_years is not None else None,
        agent=AGENT,
    )
    if rf.blocked:
        return _escalation_output(rf, inp.patient_id)

    allergies: list[str] = []
    if inp.patient_id:
        ar = await ctx.tool("emr_read", "get_allergies", {"patient_id": inp.patient_id})
        if ar.ok:
            allergies = [a["substance"] for a in _items(ar.data) if a.get("substance")]
        else:
            ctx.warnings.append(f"tool_error:get_allergies:{ar.error.code if ar.error else 'UNKNOWN'}")

    ver = _version()
    step_in = load_step(ver, "triage", "intake")
    masked_text = ctx.mask(inp.symptom_text)
    intake: StructuredIntake = await ctx.structured(
        StructuredIntake,
        system=step_in["system"],
        user=step_in["user"].format_map({
            "symptom_text": masked_text,
            "age_years": inp.age_years if inp.age_years is not None else "unknown",
            "sex": inp.sex or "unknown",
        }),
        max_tokens=step_in["max_tokens"],
    )
    intake = intake.model_copy(update={
        "chief_complaint": ctx.mask(intake.chief_complaint)[:200],
        "symptoms": [ctx.mask(s)[:60] for s in intake.symptoms[:10]],
        "associated_symptoms": [ctx.mask(s)[:60] for s in intake.associated_symptoms[:10]],
    })

    query = " ".join(p for p in [intake.chief_complaint, *intake.symptoms] if p) or masked_text
    rag_res = await ctx.retrieve(query, doc_types=["triage"])
    chunks = "\n".join(render_hit(h) for h in rag_res.hits) or "(none)"

    step_sug = load_step(ver, "triage", "suggest")
    sug: TriageSuggestion = await ctx.structured(
        TriageSuggestion,
        system=step_sug["system"],
        user=step_sug["user"].format_map({
            "intake_json": json.dumps(intake.model_dump()),
            "vitals_json": json.dumps(vitals.model_dump(exclude_none=True) if vitals else {}),
            "age_years": inp.age_years if inp.age_years is not None else "unknown",
            "sex": inp.sex or "unknown",
            "allergies_json": json.dumps(allergies),
            "kb_chunks": chunks,
        }),
        max_tokens=step_sug["max_tokens"],
    )

    dept = sug.department_code if sug.department_code in DEPARTMENTS else "GENMED"
    if dept != sug.department_code:
        ctx.warnings.append("department_fallback")
    reasons = [r.strip()[:160] for r in sug.reasons[:4] if r and r.strip()]
    if not reasons:
        reasons = ["Symptoms recorded for clinician triage review."]
    for reason in reasons:
        gr.diagnosis_filter(reason, agent=AGENT).raise_if_blocked()
    follow_ups = [q.strip()[:120] for q in sug.follow_up_questions[:3] if q and q.strip()]
    for fq in follow_ups:
        gr.check_pii_leak(fq, None, agent=AGENT).raise_if_blocked()

    dept_name = DEPARTMENTS[dept]
    reply = f"Suggested urgency: {sug.urgency}. Suggested department: {dept_name}. Reasons: {'; '.join(reasons)}."

    note_saved = False
    note_id: str | None = None
    if inp.save_note and ctx.caller.role == "nurse" and inp.encounter_id:
        symp_str = "; ".join([intake.chief_complaint, *intake.symptoms]).strip("; ")
        note_text = (
            f"AI triage suggestion (draft for nurse review). Urgency: {sug.urgency}. "
            f"Department: {dept}. Reported symptoms: {symp_str}. Reasons: {'; '.join(reasons)}."
        )[:2000]
        nr = await ctx.tool("emr_read", "create_triage_note", {"encounter_id": inp.encounter_id, "text": note_text})
        if nr.ok:
            note_saved = True
            note_id = (nr.data or {}).get("note_id")
        else:
            ctx.warnings.append(f"tool_error:create_triage_note:{nr.error.code if nr.error else 'UNKNOWN'}")

    out = TriageOutput(
        red_flag=False,
        urgency=sug.urgency,
        department_code=dept,  # type: ignore[arg-type]
        department_name=dept_name,
        reasons=reasons,
        follow_up_questions=follow_ups,
        intake=intake,
        note_saved=note_saved,
        note_id=note_id,
        reply=reply,
    )
    return SkillOutput(result=out.model_dump(), reply=reply, texts=reasons)


class TriageAgent(BaseAgent):
    agent = AGENT

    def __init__(self, llm: Any = None, tools: Any = None, retrieve_fn: Any = None):
        super().__init__(llm=llm, tools=tools or HttpToolClient(), retrieve_fn=retrieve_fn)
        self.register(
            SkillSpec(
                "triage",
                TriageInput,
                triage_skill,
                user_text=lambda i: i.symptom_text,
                vitals=lambda i: _rf_vitals(i.vitals),
                age_years=lambda i: float(i.age_years) if i.age_years is not None else None,
                max_tokens=700,
            )
        )


async def run(
    skill: str,
    input: dict,
    *,
    request: AgentRequest | None = None,
    caller: Caller | None = None,
    agent: TriageAgent | None = None,
    **kw: Any,
) -> dict:
    """Module-level entry used by the orchestrator in-process client (D10)."""
    ag = agent or TriageAgent(**kw)
    res = await (ag.run(request) if request else ag.run(skill, input, caller=caller or Caller(sub="test", role="nurse")))
    return res.model_dump(mode="json")
