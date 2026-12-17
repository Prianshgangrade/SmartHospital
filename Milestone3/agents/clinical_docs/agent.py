"""AG-003 Clinical Documentation Agent (06 5.3). Drafts encounter/discharge summaries ONLY from records fetched in
this run; every statement cites a record; saves a DRAFT only (doctor approval required, L2)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

import guardrails as gr
from agents.base import BaseAgent, SkillOutput, SkillSpec
from agents.base.models import ApprovalRequest
from agents.base.records import Statement, refs_ok, to_guard_statements
from agents.clinical_docs.models import DraftOutput, SummaryInput, SummaryStatements
from common import config
from common.errors import AppError

AGENT = "clinical_docs"
PROMPT_DIR = Path(__file__).parent / "prompts"
LABEL = {"encounter_summary": "encounter summary", "discharge_summary": "discharge summary"}
NOT_INPATIENT = "This encounter is not an inpatient stay, so there is no discharge summary to draft."


def load_step(version: str, skill: str, step: str) -> dict:
    data = yaml.safe_load((PROMPT_DIR / f"{AGENT}_{version}.yaml").read_text(encoding="utf-8"))
    return data["skills"][skill]["steps"][step]


def _fail(res) -> AppError:
    e = res.error
    return AppError(e.message if e else "tool failed", code=e.code if e else "INTERNAL_ERROR")


def _items(data: Any) -> list[dict]:
    return (data.get("items") or []) if isinstance(data, dict) else (data or [])


def build_records(enc: dict, orders: list[dict], results: list[dict]) -> list[tuple[str, str, str]]:
    """Every record id returned by the tools -> [(type, id, text)] (allergies first)."""
    out: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(t: str, i: str | None, text: str) -> None:
        if i and (t, i) not in seen:
            seen.add((t, i))
            out.append((t, i, text))

    add("encounter", enc.get("encounter_id"), f"type={enc.get('type')}; status={enc.get('status')}; "
        f"opened_at={enc.get('opened_at')}; closed_at={enc.get('closed_at')}; chief_complaint={enc.get('chief_complaint')}")
    for a in enc.get("allergies") or []:
        add("allergy", a.get("allergy_id"), f"allergy to {a.get('substance')}; reaction={a.get('reaction')}; "
            f"severity={a.get('severity')}; status={a.get('status')}")
    for d in enc.get("diagnoses") or []:
        add("diagnosis", d.get("diagnosis_id"), f"{d.get('type')} diagnosis {d.get('code')} {d.get('label')}")
    for v in enc.get("vitals") or []:
        add("vitals", v.get("vitals_id"), f"temperature_c={v.get('temperature_c')}; pulse_bpm={v.get('pulse_bpm')}; "
            f"bp={v.get('systolic_bp')}/{v.get('diastolic_bp')}; spo2_pct={v.get('spo2_pct')}; "
            f"respiratory_rate={v.get('respiratory_rate')}; recorded_at={v.get('recorded_at')}")
    for n in enc.get("notes") or []:
        add("note", n.get("note_id"), f"{n.get('kind')} note: {n.get('text')}")
    for o in [*(enc.get("orders") or []), *orders]:
        add("order", o.get("order_id"), f"lab order tests={','.join(o.get('tests') or [])}; priority={o.get('priority')}; "
            f"status={o.get('status')}")
    for p in enc.get("prescriptions") or []:
        items = "; ".join(f"{i.get('drug_name')} {i.get('dose_mg')} mg x{i.get('frequency_per_day')}/day for {i.get('days')} days"
                          for i in p.get("items") or [])
        add("prescription", p.get("prescription_id"), f"prescription status={p.get('status')}: {items}")
    for r in results:
        for ln in r.get("results") or []:
            add("result", f"{r.get('order_id')}:{ln.get('test_code')}",
                f"{ln.get('test_code')} = {ln.get('value')} {ln.get('unit')} (ref {ln.get('ref_low')}-{ln.get('ref_high')}, "
                f"flag {ln.get('flag')})")
    return out


async def _statements(ctx, kind: str, table: str, allowed: set[tuple[str, str]], strict: bool) -> SummaryStatements:
    step = load_step(config.get("ACTIVE_PROMPT_VERSION", "v1"), kind, "statements")
    user = step["user"].format_map({"kind": kind, "records": table,
                                    "strict": "STRICT MODE: write only facts quoted verbatim from a record." if strict else ""})
    return await ctx.structured(SummaryStatements, system=step["system"], user=user, max_tokens=step.get("max_tokens", 1800))


async def summarise(ctx, inp: SummaryInput) -> SkillOutput:
    kind = ctx.request.skill
    # (1) records: encounter is required, orders and results are optional reads
    er = await ctx.tool("emr_read", "get_encounter", {"encounter_id": inp.encounter_id})
    if not er.ok:
        raise _fail(er)
    enc = er.data or {}
    if enc.get("patient_id"):
        ctx.run_patient_ids.add(enc["patient_id"])
    orders: list[dict] = []
    results: list[dict] = []
    orr = await ctx.tool("emr_read", "get_orders", {"encounter_id": inp.encounter_id})
    if orr.ok:
        orders = _items(orr.data)
    else:
        ctx.warnings.append(f"tool_error:get_orders:{orr.error.code if orr.error else 'UNKNOWN'}")
    rr = await ctx.tool("emr_read", "get_results", {"encounter_id": inp.encounter_id})
    if rr.ok:
        results = _items(rr.data)
    else:
        ctx.warnings.append(f"tool_error:get_results:{rr.error.code if rr.error else 'UNKNOWN'}")
    # (2) discharge summary only for inpatient stays
    if kind == "discharge_summary" and enc.get("type") != "ipd":
        out = DraftOutput(draft_id=None, kind=kind, encounter_id=inp.encounter_id, text="", reply=NOT_INPATIENT)
        return SkillOutput(result=out.model_dump(), reply=NOT_INPATIENT)
    # (3) record table: only ids returned by the tools may be cited
    records = build_records(enc, orders, results)
    allowed = {(t, i) for t, i, _ in records}
    ctx.known_refs |= {i for _, i, _ in records}
    lines = [f"[{t}:{i}] {gr.screen_injection(ctx.mask(text), mode='tool', agent=AGENT).text}" for t, i, text in records]
    table = gr.wrap_data("\n".join(lines))
    # (4)+(5) LLM statements; grounding check; ONE strict retry
    stm: list[Statement] = []
    for strict in (False, True):
        got = await _statements(ctx, kind, table, allowed, strict)
        stm = got.statements
        if refs_ok(stm, allowed) and not gr.grounding_check(to_guard_statements(stm), ctx.known_refs, agent=AGENT).blocked:
            break
        stm = []
    if not stm:
        gr.block("ungrounded", "output", AGENT).raise_if_blocked()
    # (6) save as DRAFT (last step)
    text = "\n".join("- " + s.text for s in stm)
    payload = [s.model_dump() for s in stm]
    sr = await ctx.tool("emr_read", "save_summary_draft", {"encounter_id": inp.encounter_id, "kind": kind, "text": text,
                                                         "statements": payload, "status": "DRAFT"})
    if not sr.ok:
        raise _fail(sr)
    draft_id = (sr.data or {}).get("draft_id")
    reply = (f"Draft {LABEL[kind]} saved as {draft_id} with {len(stm)} sourced statements. "
             "Please review, edit and approve it in your approval queue.")
    out = DraftOutput(draft_id=draft_id, kind=kind, encounter_id=inp.encounter_id, text=text, statements=stm,
                      record_count=len(records), reply=reply)
    return SkillOutput(
        result=out.model_dump(), reply=reply, statements=to_guard_statements(stm),
        approval_request=ApprovalRequest(
            action_kind=kind, required_role="doctor", patient_id=enc.get("patient_id") or inp.patient_id,
            draft_ref=str(draft_id), allowed_decisions=["approve", "reject"],
            draft={"draft_id": draft_id, "kind": kind, "encounter_id": inp.encounter_id, "text": text,
                   "statements": payload}))


class ClinicalDocsAgent(BaseAgent):
    agent = AGENT

    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        for sk in ("encounter_summary", "discharge_summary"):
            self.register(SkillSpec(sk, SummaryInput, summarise, max_tokens=1800))
