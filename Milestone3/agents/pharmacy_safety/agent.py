"""Pharmacy Safety Agent (AG-005, L1 advisory). Skill check_prescription (06 5.5).

The agent never decides and calls no write tool: it returns warnings with KB citations plus an approval_request
(pharmacy_warning_decision, role pharmacist) when >= 1 warning exists. Deterministic pharmacy warnings are never
removed or downgraded."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

import guardrails as gr
from agents.base import BaseAgent, SkillOutput, SkillSpec
from agents.base.models import AgentRequest, ApprovalRequest, Caller, Citation
from agents.pharmacy_safety import rules
from agents.pharmacy_safety.models import CheckInput, CheckOutput, WarningOut, WarningTexts
from common import config
from common.errors import AppError
from common.mcp import HttpToolClient

AGENT = "pharmacy_safety"
PROMPT_DIR = Path(__file__).parent / "prompts"


def load_step(version: str, skill: str, step: str) -> dict:
    data = yaml.safe_load((PROMPT_DIR / f"{AGENT}_{version}.yaml").read_text(encoding="utf-8"))
    return data["skills"][skill]["steps"][step]


def _fail(res) -> AppError:
    e = res.error
    return AppError(e.message if e else "tool failed", code=e.code if e else "INTERNAL_ERROR")


async def check_prescription(ctx, inp: CheckInput) -> SkillOutput:
    # (1) prescription + deterministic warnings (required)
    res = await ctx.tool("pharmacy", "get_prescription", {"prescription_id": inp.prescription_id})
    if not res.ok:
        raise _fail(res)
    rx = res.data
    items = rx.get("items") or []
    patient_id = rx.get("patient_id") or inp.patient_id
    if inp.patient_id and rx.get("patient_id") and inp.patient_id != rx["patient_id"]:
        raise AppError("patient does not match the prescription", code="VALIDATION_ERROR")
    if patient_id:
        ctx.run_patient_ids.add(patient_id)
    ctx.known_refs |= {inp.prescription_id, *(i["drug_id"] for i in items)}
    names = {i["drug_id"]: i.get("drug_name") or i["drug_id"] for i in items}
    pharmacy_w = [w for w in (rx.get("warnings") or [])]
    # (2) allergies (optional read) + agent-side deterministic allergy rule
    extra: list[dict] = []
    if patient_id:
        ar = await ctx.tool("emr_read", "get_allergies", {"patient_id": patient_id})
        if ar.ok:
            allergies = (ar.data or {}).get("items", []) if isinstance(ar.data, dict) else (ar.data or [])
            extra += rules.allergy_warnings(items, allergies)
        else:
            ctx.warnings.append(f"tool_error:get_allergies:{ar.error.code if ar.error else 'UNKNOWN'}")
    # (3) stock: items short on hand (max 5)
    stock_ok = True
    short = [i for i in items if i.get("on_hand") is not None and i["on_hand"] < i["quantity"]][:5]
    for it in short:
        sr = await ctx.tool("pharmacy", "check_stock", {"drug_id": it["drug_id"], "quantity": it["quantity"]})
        if sr.ok and sr.data.get("sufficient") is False:
            stock_ok = False
            extra.append({"type": "STOCK", "severity": "MODERATE", "drug_id": it["drug_id"], "other_drug_id": None,
                          "code": "STOCK_SHORT", "source_id": None, "origin": "agent"})
        elif not sr.ok:
            ctx.warnings.append(f"tool_error:check_stock:{sr.error.code if sr.error else 'UNKNOWN'}")
    # (4) merge + sort + ids
    merged = rules.merge_warnings(pharmacy_w, extra)
    stock_ok = stock_ok and not any(w["type"] == "STOCK" for w in merged)
    # (5) citations from the knowledge base
    kb_missing: list[str] = []
    kb_text: dict[str, str] = {}
    by_src: dict[str, list[Citation]] = {}
    for sid in sorted({w["source_id"] for w in merged if w.get("source_id")}):
        drugs = " ".join(names.get(w["drug_id"], w["drug_id"]) for w in merged if w.get("source_id") == sid)
        rr = await ctx.retrieve(f"{drugs} interaction allergy dose", doc_types=["di"], source_ids=[sid])
        hits = [h for h in rr.hits if h.source_id == sid]
        if hits:
            by_src[sid] = [Citation(source_id=sid, title=hits[0].title, url=hits[0].url)]
            kb_text[sid] = " ".join(h.text for h in hits[:2])
    for w in merged:
        w["citations"] = by_src.get(w.get("source_id"), []) if w.get("source_id") else []
        if w.get("source_id") and not w["citations"]:
            kb_missing.append(w["warning_id"])
            ctx.warnings.append(f"kb_missing:{w['warning_id']}")
    # (6) explanations: model phrasing, grounded, else template
    texts: dict[str, str] = {}
    if merged:
        texts = await _explain(ctx, inp, merged, names, kb_text)
    out_w = []
    for w in merged:
        model_text = texts.get(w["warning_id"])
        out_w.append(WarningOut(
            warning_id=w["warning_id"], type=w["type"], severity=w["severity"], drug_id=w["drug_id"],
            other_drug_id=w.get("other_drug_id"), code=w["code"], source_id=w.get("source_id"),
            explanation=model_text or rules.template_text(w, names), citations=w["citations"],
            origin=w["origin"], explanation_source="model" if model_text else "template"))
    highest = out_w[0].severity if out_w else "NONE"
    reply = (f"{len(out_w)} warning(s), highest {highest}. Pharmacist decision required." if out_w
             else "No warnings found.")
    out = CheckOutput(prescription_id=inp.prescription_id, warnings=out_w, highest_severity=highest,
                      stock_ok=stock_ok, kb_missing=kb_missing, reply=reply)
    approval = None
    if out_w:
        approval = ApprovalRequest(action_kind="pharmacy_warning_decision", required_role="pharmacist",
                                   patient_id=patient_id, draft_ref=inp.prescription_id,
                                   draft={"prescription_id": inp.prescription_id,
                                          "warnings": [w.model_dump() for w in out_w]},
                                   allowed_decisions=["approve", "override", "reject"])
    return SkillOutput(result=out.model_dump(), reply=reply, texts=[w.explanation for w in out_w],
                       approval_request=approval)


async def _explain(ctx, inp: CheckInput, merged: list[dict], names: dict, kb_text: dict) -> dict[str, str]:
    """warning_text step; returns {warning_id: explanation} for grounded items only (others -> template)."""
    step = load_step(config.get("ACTIVE_PROMPT_VERSION", "v1"), "check_prescription", "warning_text")
    refs = sorted(ctx.known_refs)
    import json
    wj = json.dumps([{k: w.get(k) for k in ("warning_id", "type", "severity", "drug_id", "other_drug_id", "code",
                                              "source_id")} | {"drug_name": names.get(w["drug_id"])} for w in merged])
    kb = "\n".join(ctx.tool_text(f"[{sid}] {t}") for sid, t in kb_text.items()) or "(none)"
    user = step["user"].format_map({"prescription_id": inp.prescription_id, "warnings_json": wj,
                                    "refs_json": json.dumps(refs), "kb_text": kb})
    wanted = {w["warning_id"] for w in merged}
    for strict in (False, True):
        system = step["system"] + ("\nReturn only the JSON object. Cite only allowed references." if strict else "")
        try:
            res: WarningTexts = await ctx.structured(WarningTexts, system=system, user=user, max_tokens=step["max_tokens"])
        except AppError as e:
            if e.code in ("LLM_RATE_LIMIT", "LLM_TIMEOUT", "LLM_FILTERED"):
                ctx.warnings.append("explanation_fallback")
                return {}
            raise
        stm = [{"text": i.explanation, "source_refs": [r.id for r in i.source_refs]} for i in res.items]
        ok = not gr.grounding_check(stm, ctx.known_refs, agent=AGENT).blocked
        good = {i.warning_id: i.explanation for i in res.items if i.warning_id in wanted and not _directive(i.explanation)}
        if ok and set(good) == wanted:
            return good
    ctx.warnings.append("explanation_fallback")
    return {}


def _directive(text: str) -> bool:
    """No warning text may tell the pharmacist to dispense / not dispense (acceptance 5)."""
    t = text.lower()
    return any(p in t for p in ("do not dispense", "don't dispense", "should dispense", "must dispense",
                                "dispense this", "do not give", "withhold", "refuse to dispense"))


class PharmacySafetyAgent(BaseAgent):
    agent = AGENT

    def __init__(self, llm: Any = None, tools: Any = None, retrieve_fn: Any = None):
        super().__init__(llm=llm, tools=tools or HttpToolClient(), retrieve_fn=retrieve_fn)
        self.register(SkillSpec("check_prescription", CheckInput, check_prescription, max_tokens=900))


async def run(skill: str, input: dict, *, request: AgentRequest | None = None, agent: PharmacySafetyAgent | None = None,
              caller: Caller | None = None) -> dict:
    """Module-level entry used by the orchestrator in-process client (D10)."""
    a = agent or PharmacySafetyAgent()
    if request is not None:
        res = await a.run(request)
    else:
        res = await a.run(skill, input, caller=caller or Caller(sub="test", role="pharmacist"))
    return res.model_dump()
