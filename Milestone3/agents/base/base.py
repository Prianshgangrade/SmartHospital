"""BaseAgent: one run = validate -> input guard (red flags BEFORE any model call) -> mask -> skill pipeline ->
output guard -> disclaimer -> AgentResult. Spans agent.run / guardrail.check / llm.call; metrics sh.agent.runs,
sh.agent.duration_ms, sh.llm.tokens, sh.llm.errors. Exceptions never escape run()."""
from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

import guardrails as gr
from agents.base.llm import get_llm
from agents.base.models import (
    AgentRequest,
    AgentResult,
    ApprovalRequest,
    Block,
    Citation,
    Escalation,
    Source,
    Usage,
)
from common import config, metrics
from common import logging as shlog
from common.errors import AppError, GuardrailBlocked
from common.mcp.types import Caller
from common.telemetry import record_error, start_span

log = shlog.get_logger("agent")
CLINICAL_AGENTS = {"triage", "clinical_docs", "lab_results", "pharmacy_safety"}
PATIENT_FACING = {"concierge", "triage", "lab_results"}


class SkillOutput(BaseModel):
    """What a skill handler returns."""
    result: dict | None = None
    reply: str | None = None
    texts: list[str] = []                 # extra model-written texts to run through the output filters
    statements: list[dict] = []           # [{text, source_refs[]}] for grounding_check
    require_citation: bool = False
    sources: list[Source] = []
    citations: list[Citation] = []
    approval_request: ApprovalRequest | None = None
    escalation: Escalation | None = None
    state: dict | None = None
    warnings: list[str] = []


@dataclass
class SkillSpec:
    id: str
    input_model: type[BaseModel]
    handler: Callable[[AgentContext, Any], Awaitable[SkillOutput]]
    user_text: Callable[[BaseModel], str | None] | None = None   # free text of the input (for guards + masking)
    vitals: Callable[[BaseModel], dict | None] | None = None      # structured vitals (RF17)
    age_years: Callable[[BaseModel], float | None] | None = None
    max_tokens: int = 800
    llm_budget_check: str = "input"       # "input" | "at_llm" (A13)
    patient_facing: bool | None = None


@dataclass
class AgentContext:
    request: AgentRequest
    agent: str
    llm: Any
    tools: Any = None                     # ToolClient
    retrieve_fn: Callable[..., Any] | None = None
    usage: Usage = field(default_factory=Usage)
    warnings: list[str] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)
    known_refs: set[str] = field(default_factory=set)
    skill: SkillSpec | None = None
    run_patient_ids: set[str] = field(default_factory=set)

    @property
    def caller(self) -> Caller:
        return self.request.caller

    def mask(self, text: str | None) -> str:
        k = self.request.known_values
        return gr.mask_pii(text, k.model_dump() if k else None)

    def tool_text(self, text: str) -> str:
        """Tool/RAG free text -> screened (injection tool mode) and wrapped in <data>."""
        return gr.wrap_data(gr.screen_injection(text, mode="tool", agent=self.agent).text or "")

    async def structured(self, model_cls: type[BaseModel], *, system: str, user: str, max_tokens: int | None = None):
        if self.usage.llm_calls >= gr.tools.MAX_LLM_CALLS_PER_RUN:
            raise AppError("too many model calls in one run", code="INTERNAL_ERROR")
        if self.skill and self.skill.llm_budget_check == "at_llm":
            gr.check_token_budget(self.agent, self.request.budget_remaining_tokens).raise_if_blocked()
        cap = min(max_tokens or (self.skill.max_tokens if self.skill else 800), config.get_int("MAX_TOKENS_PER_REQUEST", 2000))
        r = await self.llm.structured(model_cls, system=system, user=user, agent=self.agent, max_tokens=cap)
        self.usage.llm_calls += 1
        self.usage.tokens_prompt += r.tokens_prompt
        self.usage.tokens_completion += r.tokens_completion
        return r.value

    async def tool(self, server: str, tool: str, args: dict, **opts: Any):
        """Allow-list, scope and confirmation are enforced by the ToolClient BEFORE the network call."""
        res = await self.tools.call(server, tool, args, caller=self.caller, agent=self.agent,
                                    correlation_id=self.request.correlation_id,
                                    calls_so_far=self.usage.tool_calls,
                                    run_patient_ids=self.run_patient_ids, **opts)
        self.usage.tool_calls += 1
        return res

    async def retrieve(self, query: str, k: int | None = None, doc_types: list[str] | None = None,
                       source_ids: list[str] | None = None):
        from rag.retrieve import aretrieve
        fn = self.retrieve_fn or aretrieve
        flt = {k_: v for k_, v in (("doc_types", doc_types), ("source_ids", source_ids)) if v}
        res = await fn(self.mask(query), k, flt, agent=self.agent)
        self.usage.rag_calls += 1
        for c in res.citations:
            self.known_refs.add(c.source_id)
            if not any(s.id == c.source_id for s in self.sources):
                self.sources.append(Source(kind="kb", id=c.source_id, title=c.title, url=c.url))
            if not any(x.source_id == c.source_id for x in self.citations):
                self.citations.append(Citation(source_id=c.source_id, title=c.title, url=c.url))
        return res


class BaseAgent:
    agent: str = "base"
    prompt_version: str = "v1"

    def __init__(self, llm: Any = None, tools: Any = None, retrieve_fn: Callable[..., Any] | None = None):
        self.llm = llm if llm is not None else get_llm()
        self.tools = tools
        self.retrieve_fn = retrieve_fn
        self.skills: dict[str, SkillSpec] = {}

    def register(self, spec: SkillSpec) -> SkillSpec:
        self.skills[spec.id] = spec
        return spec

    @property
    def disclaimer(self) -> str:
        return gr.CLINICAL_DISCLAIMER if self.agent in CLINICAL_AGENTS else gr.GENERAL_AI_LABEL

    # ------------------------------------------------------------------ public entry points
    async def run(self, request: AgentRequest | str, input: dict | None = None, *, caller: Caller | None = None,
                  **kw: Any) -> AgentResult:
        """run(AgentRequest) or run(skill, input, caller=Caller(...), **AgentRequest fields)."""
        if isinstance(request, str):
            request = AgentRequest(agent=self.agent, skill=request, input=input or {},
                                   caller=caller or Caller(sub="test", role="service"), **kw)
        t0 = time.perf_counter()
        ctx = AgentContext(request=request, agent=self.agent, llm=self.llm, tools=self.tools,
                           retrieve_fn=self.retrieve_fn)
        with start_span("agent.run", {"agent": self.agent, "intent": request.skill, "run_id": request.run_id,
                                      "mode": "inprocess"}, parent_traceparent=request.traceparent) as span:
            with shlog.bind(correlation_id=request.correlation_id, user_role=request.caller.role):
                res = await self._run(request, ctx)
            res.duration_ms = int((time.perf_counter() - t0) * 1000)
            try:
                span.set_attribute("status", res.status)
            except Exception:
                pass
            m_status = {"COMPLETED": "ok", "ESCALATED": "blocked", "BLOCKED": "blocked", "FAILED": "failed"}[res.status]
            metrics.add("sh.agent.runs", agent=self.agent, status=m_status)
            metrics.observe("sh.agent.duration_ms", res.duration_ms, agent=self.agent)
            log.info("agent.run.completed", agent=self.agent, status=res.status, duration_ms=res.duration_ms,
                     run_id=request.run_id)
        return res

    # ------------------------------------------------------------------ internals
    def _result(self, req: AgentRequest, ctx: AgentContext, status: str, **kw: Any) -> AgentResult:
        return AgentResult(run_id=req.run_id, agent=self.agent, skill=req.skill, correlation_id=req.correlation_id,
                           status=status, disclaimer=self.disclaimer, usage=ctx.usage,
                           warnings=ctx.warnings, **kw)  # type: ignore[arg-type]

    def _blocked(self, req, ctx, g: gr.GuardResult) -> AgentResult:
        if g.escalate:
            return self._result(req, ctx, "ESCALATED", reply=g.message, escalation=Escalation(
                category=g.category or "red_flag", matched=g.matched, message=g.message or ""),
                approval_request=ApprovalRequest(action_kind="triage_red_flag_ack", required_role="nurse",
                                                 patient_id=req.caller.patient_id or req.input.get("patient_id"),
                                                 draft_ref=",".join(g.matched), draft={"matched": g.matched},
                                                 allowed_decisions=["approve", "reject"]))
        return self._result(req, ctx, "BLOCKED", reply=g.message, block=Block(
            rule=g.rule or "unknown", stage=g.stage or "input", message=g.message or gr.REFUSAL_INJECTION))

    async def _run(self, req: AgentRequest, ctx: AgentContext) -> AgentResult:
        try:
            spec = self.skills.get(req.skill)
            if spec is None:
                return self._result(req, ctx, "FAILED", error={"code": "VALIDATION_ERROR", "message": "unknown skill"})
            ctx.skill = spec
            try:
                inp = spec.input_model.model_validate(req.input)
            except ValidationError:
                return self._result(req, ctx, "FAILED", error={"code": "VALIDATION_ERROR", "message": "invalid input"})
            if inp is not None and getattr(inp, "patient_id", None):
                ctx.run_patient_ids.add(inp.patient_id)
            if req.caller.patient_id:
                ctx.run_patient_ids.add(req.caller.patient_id)
            text = spec.user_text(inp) if spec.user_text else None
            # ---- input guard (no model call has happened yet)
            if req.trigger in ("chat", "test"):
                g = self._input_guard(req, spec, inp, text)
                if g is not None:
                    return self._blocked(req, ctx, g)
            elif spec.vitals:  # event runs still get the structured vitals check
                g = gr.red_flag_check(None, vitals=spec.vitals(inp), age_years=spec.age_years(inp) if spec.age_years else None,
                                      agent=self.agent)
                if g.blocked:
                    return self._blocked(req, ctx, g)
            # ---- mask free text that may enter a prompt
            if text is not None and hasattr(inp, "model_copy"):
                pass  # skills call ctx.mask() on the text they put into prompts
            # ---- skill pipeline
            try:
                out = await spec.handler(ctx, inp)
            except GuardrailBlocked as e:
                d = e.details or {}
                return self._result(req, ctx, "BLOCKED", reply=e.message, block=Block(
                    rule=d.get("rule", "unknown"), stage=d.get("stage", "tool"), message=e.message))
            if out.escalation is not None:
                return self._result(req, ctx, "ESCALATED", result=out.result, reply=out.reply,
                                    escalation=out.escalation, approval_request=out.approval_request).model_copy(
                    update={"warnings": [*ctx.warnings, *out.warnings]})
            # ---- output guard
            g = self._output_guard(req, ctx, spec, out)
            if g is not None:
                return self._blocked(req, ctx, g)
            sources = {(s.kind, s.id): s for s in [*ctx.sources, *out.sources]}
            cits = {c.source_id: c for c in [*ctx.citations, *out.citations]}
            return self._result(req, ctx, "COMPLETED", result=out.result, reply=out.reply,
                                sources=list(sources.values()), citations=list(cits.values()),
                                approval_request=out.approval_request, state=out.state).model_copy(
                update={"warnings": [*ctx.warnings, *out.warnings]})
        except GuardrailBlocked as e:
            d = e.details or {}
            return self._result(req, ctx, "BLOCKED", reply=e.message, block=Block(
                rule=d.get("rule", "unknown"), stage=d.get("stage", "tool"), message=e.message))
        except AppError as e:
            record_error(e, e.code)
            log.warning("agent.failed", agent=self.agent, error_code=e.code)
            return self._result(req, ctx, "FAILED", error={"code": e.code, "message": e.message})
        except Exception as e:  # noqa: BLE001
            record_error(e, "INTERNAL_ERROR")
            log.error("agent.failed", agent=self.agent, error_code="INTERNAL_ERROR", exc=e)
            return self._result(req, ctx, "FAILED", error={"code": "INTERNAL_ERROR", "message": "agent failed"})

    def _input_guard(self, req: AgentRequest, spec: SkillSpec, inp: Any, text: str | None) -> gr.GuardResult | None:
        a = self.agent
        checks: list[Callable[[], gr.GuardResult]] = []
        if spec.llm_budget_check == "input":
            checks.append(lambda: gr.check_token_budget(a, req.budget_remaining_tokens))
        checks.append(lambda: gr.red_flag_check(text, vitals=spec.vitals(inp) if spec.vitals else None,
                                                age_years=spec.age_years(inp) if spec.age_years else None, agent=a))
        if text:
            checks.append(lambda: gr.screen_injection(text, mode="user", agent=a))
            checks.append(lambda: gr.check_scope_input(text, req.caller.role, req.caller.patient_id, agent=a))
            if a in PATIENT_FACING:
                checks.append(lambda: gr.diagnosis_input_check(text, agent=a))
        for c in checks:
            with start_span("guardrail.check", {"stage": "input", "agent": a}):
                r = c()
            if r.blocked:
                return r
        return None

    def _output_guard(self, req: AgentRequest, ctx: AgentContext, spec: SkillSpec, out: SkillOutput) -> gr.GuardResult | None:
        a = self.agent
        facing = spec.patient_facing if spec.patient_facing is not None else a in PATIENT_FACING
        texts = [t for t in [out.reply, *out.texts] if t]
        other = (req.state or {}).get("other_known") if isinstance(req.state, dict) else None
        for t in texts:
            if facing:
                r = gr.diagnosis_filter(t, agent=a)
                if r.blocked:
                    return r
            r = gr.check_pii_leak(t, other, agent=a)
            if r.blocked:
                return r
        refs = ctx.known_refs | {s.id for s in ctx.sources} | {s.id for s in out.sources}
        if out.statements or out.require_citation:
            r = gr.grounding_check(out.statements, refs, citations=[*ctx.citations, *out.citations],
                                   require_citation=out.require_citation, agent=a)
            if r.blocked:
                return r
        return None
