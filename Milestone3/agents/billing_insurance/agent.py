"""Billing and Insurance Agent (AG-006): precheck_claim, explain_bill; supports BILLING_BACKEND=local|foundry."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

import guardrails as gr
from agents.base import BaseAgent, SkillOutput, SkillSpec
from agents.base.models import AgentRequest, AgentResult, ApprovalRequest, Caller, Citation
from agents.billing_insurance import rules
from agents.billing_insurance.models import (
    Anomaly,
    BillExplanation,
    BillingOutput,
    ExplainInput,
    FindingOut,
    LineExplanation,
    PrecheckInput,
)
from agents.billing_insurance.money import fmt, get_minor
from common import config
from common.errors import AppError
from common.mcp import HttpToolClient

AGENT = "billing_insurance"
PROMPT_DIR = Path(__file__).parent / "prompts"


def load_step(version: str, skill: str, step: str) -> dict:
    data = yaml.safe_load((PROMPT_DIR / f"{AGENT}_{version}.yaml").read_text(encoding="utf-8"))
    return data["skills"][skill]["steps"][step]


def _version() -> str:
    return str(config.get("ACTIVE_PROMPT_VERSION", "v1") or "v1")


def _fail(res) -> AppError:
    e = res.error
    return AppError(e.message if e else "tool failed", code=e.code if e else "INTERNAL_ERROR")


def _items(data: Any) -> list[dict]:
    return (data.get("items") or []) if isinstance(data, dict) else (data or [])


def _figures_text(inv: dict) -> list[str]:
    return sorted({fmt(v) for v in rules.invoice_figures(inv)})


async def _explain(
    ctx,
    skill: str,
    inv: dict,
    anomalies: list[Anomaly],
    findings: list[dict],
    kb_text: dict[str, str],
) -> tuple[str, list[LineExplanation], str]:
    """Return (explanation_text, line_explanations, source='model'|'template')."""
    step = load_step(_version(), skill, "explain_bill")
    allowed = rules.invoice_figures(inv) | rules.allowed_counts(inv, len(findings))
    inv_brief = {
        "invoice_id": inv.get("invoice_id"),
        "type": inv.get("type"),
        "status": inv.get("status"),
        "subtotal": fmt(get_minor(inv, "subtotal") or 0),
        "total": fmt(get_minor(inv, "total") or 0),
        "paid_total": fmt(get_minor(inv, "paid_total") or 0),
        "balance": fmt(get_minor(inv, "balance") or 0),
        "lines": [
            {
                "line_no": ln.get("line_no"),
                "description": ln.get("description"),
                "category": ln.get("category"),
                "quantity": ln.get("quantity"),
                "unit_price": fmt(get_minor(ln, "unit_price") or 0),
                "line_total": fmt(get_minor(ln, "line_total") or 0),
            }
            for ln in (inv.get("lines") or [])
        ],
    }
    kb = "\n".join(ctx.tool_text(f"[{sid}] {t}") for sid, t in kb_text.items()) or "(none)"
    user = step["user"].format_map({
        "invoice_json": json.dumps(inv_brief),
        "figures_json": json.dumps(_figures_text(inv)),
        "anomalies_json": json.dumps([a.model_dump() for a in anomalies]),
        "findings_json": json.dumps([
            {k: f.get(k) for k in ("rule_id", "severity", "message", "detail")} for f in findings
        ]),
        "kb_chunks": kb,
    })
    for strict in (False, True):
        system = step["system"] + (
            "\nReturn only the JSON object. Quote ONLY amounts in Allowed monetary figures." if strict else ""
        )
        try:
            res: BillExplanation = await ctx.structured(
                BillExplanation, system=system, user=user, max_tokens=step["max_tokens"]
            )
        except AppError as e:
            if e.code in ("LLM_RATE_LIMIT", "LLM_TIMEOUT", "LLM_FILTERED"):
                ctx.warnings.append("explanation_fallback")
                break
            raise
        texts = [res.summary] + ([res.findings_explanation] if res.findings_explanation else [])
        texts += [ln.text for ln in res.line_explanations]
        ok = all(
            not gr.grounding_billing(rules.strip_ids(t), allowed, agent=AGENT).blocked
            for t in texts
            if t
        )
        if ok and res.summary.strip():
            combined = " ".join(p.strip() for p in [res.summary, res.findings_explanation or ""] if p and p.strip())
            return combined[:1500], res.line_explanations, "model"
        if strict:
            ctx.warnings.append("explanation_fallback")
    tmpl, tmpl_lines = rules.template_explanation(inv, findings)
    return tmpl, [LineExplanation.model_validate(x) for x in tmpl_lines], "template"


async def _run_billing(ctx, inp: PrecheckInput | ExplainInput, do_precheck: bool) -> SkillOutput:
    # (1) invoice (required)
    ir = await ctx.tool("billing", "get_invoice", {"invoice_id": inp.invoice_id})
    if not ir.ok:
        raise _fail(ir)
    inv = ir.data or {}
    pid = inv.get("patient_id") or inp.patient_id
    if inp.patient_id and inv.get("patient_id") and inp.patient_id != inv["patient_id"]:
        raise AppError("patient does not match the invoice", code="VALIDATION_ERROR")
    if pid:
        ctx.run_patient_ids.add(pid)
    ctx.known_refs.add(inp.invoice_id)

    # (2) charges (optional read for line-to-charge reconciliation)
    charges: list[dict] = []
    cr = await ctx.tool("billing", "get_charges", {"invoice_id": inp.invoice_id})
    if cr.ok:
        charges = _items(cr.data)
    else:
        ctx.warnings.append(f"tool_error:get_charges:{cr.error.code if cr.error else 'UNKNOWN'}")

    anomalies = [Anomaly.model_validate(a) for a in rules.anomalies(inv, charges)]
    inv_type = str(inv.get("type") or "opd").lower()

    # (3) deterministic pre-check when requested
    findings_raw: list[dict] = []
    precheck_result: str | None = None
    precheck_ref: str | None = None
    if do_precheck:
        pr = await ctx.tool("billing", "precheck_claim", {"invoice_id": inp.invoice_id})
        if not pr.ok:
            raise _fail(pr)
        pdata = pr.data or {}
        precheck_ref = pdata.get("precheck_id")
        findings_raw = rules.normalise_findings(pdata.get("findings") or [], inv_type)
        has_blocker = any(f["severity"] == "BLOCKER" for f in findings_raw)
        raw_res = str(pdata.get("result") or "")
        precheck_result = "PRECHECKED_ISSUES" if (has_blocker or raw_res in ("issues_found", "PRECHECKED_ISSUES")) else "PRECHECKED_OK"

    # (4) KB citations for findings
    kb_cits: dict[str, Citation] = {}
    kb_text: dict[str, str] = {}
    for kb_id in sorted({f["kb_id"] for f in findings_raw if f.get("kb_id")}):
        rr = await ctx.retrieve(f"{inv_type} claim rule {kb_id}", doc_types=["tariff"], source_ids=[kb_id])
        hits = [h for h in rr.hits if h.source_id == kb_id]
        if hits:
            kb_cits[kb_id] = Citation(source_id=kb_id, title=hits[0].title, url=hits[0].url)
            kb_text[kb_id] = " ".join(h.text for h in hits[:2])

    findings_out = [
        FindingOut(
            rule_id=f["rule_id"],
            severity=f["severity"],
            message=f["message"],
            detail=f.get("detail"),
            source_ref=f.get("source_ref"),
            kb_citation=kb_cits.get(f["kb_id"]) if f.get("kb_id") else None,
        )
        for f in findings_raw
    ]

    # (5) plain-language grounded explanation
    explanation, line_exps, exp_source = await _explain(
        ctx, "precheck_claim" if do_precheck else "explain_bill", inv, anomalies, findings_raw, kb_text
    )

    total_minor = get_minor(inv, "total") or 0
    claim_ready = bool(do_precheck and precheck_result == "PRECHECKED_OK" and not anomalies)
    n_blockers = sum(1 for f in findings_out if f.severity == "BLOCKER")
    first = rules.first_sentence(explanation)
    if do_precheck:
        suffix = (
            " Claim is ready for submission approval."
            if claim_ready
            else f" {n_blockers} blocking finding(s) must be fixed first."
        )
        reply = (first + suffix).strip()
    else:
        reply = first or explanation

    out = BillingOutput(
        invoice_id=inp.invoice_id,
        invoice_total_minor=total_minor,
        findings=findings_out,
        precheck_result=precheck_result,  # type: ignore[arg-type]
        precheck_ref=precheck_ref,
        anomalies=anomalies,
        explanation=explanation,
        line_explanations=line_exps,
        explanation_source=exp_source,  # type: ignore[arg-type]
        claim_ready=claim_ready,
        reply=reply,
    )
    approval = None
    if claim_ready:
        approval = ApprovalRequest(
            action_kind="claim_submission",
            required_role="billing_officer",
            patient_id=pid,
            draft_ref=precheck_ref or inp.invoice_id,
            draft={
                "invoice_id": inp.invoice_id,
                "precheck_ref": precheck_ref,
                "result": precheck_result,
                "findings": [f.model_dump() for f in findings_out],
                "explanation": explanation,
            },
            allowed_decisions=["approve", "reject"],
        )
    texts = [explanation, reply, *(ln.text for ln in line_exps)]
    return SkillOutput(result=out.model_dump(), reply=reply, texts=texts, approval_request=approval)


async def precheck_claim(ctx, inp: PrecheckInput) -> SkillOutput:
    return await _run_billing(ctx, inp, do_precheck=True)


async def explain_bill(ctx, inp: ExplainInput) -> SkillOutput:
    return await _run_billing(ctx, inp, do_precheck=False)


class BillingInsuranceAgent(BaseAgent):
    agent = AGENT

    def __init__(self, llm: Any = None, tools: Any = None, retrieve_fn: Any = None, backend: str | None = None):
        super().__init__(llm=llm, tools=tools or HttpToolClient(), retrieve_fn=retrieve_fn)
        self.backend = (backend or config.get("BILLING_BACKEND", "local") or "local").lower()
        self._foundry: Any = None
        self.register(SkillSpec("precheck_claim", PrecheckInput, precheck_claim, max_tokens=900))
        self.register(SkillSpec("explain_bill", ExplainInput, explain_bill, max_tokens=900))

    async def run(self, request: AgentRequest | str, input: dict | None = None, *, caller: Caller | None = None,
                  **kw: Any) -> AgentResult:
        if self.backend == "foundry":
            from agents.billing_insurance.foundry_backend import FoundryBackend
            if self._foundry is None:
                self._foundry = FoundryBackend(local_agent=self)
            if isinstance(request, str):
                request = AgentRequest(
                    agent=self.agent,
                    skill=request,
                    input=input or {},
                    caller=caller or Caller(sub="test", role="billing_officer"),
                    **kw,
                )
            return await self._foundry.run(request)
        return await super().run(request, input, caller=caller, **kw)


async def run(
    skill: str,
    input: dict,
    *,
    request: AgentRequest | None = None,
    caller: Caller | None = None,
    agent: BillingInsuranceAgent | None = None,
    **kw: Any,
) -> dict:
    """Module-level entry used by the orchestrator in-process client (D10)."""
    ag = agent or BillingInsuranceAgent(**kw)
    res = await (
        ag.run(request) if request else ag.run(skill, input, caller=caller or Caller(sub="test", role="billing_officer"))
    )
    return res.model_dump(mode="json")
