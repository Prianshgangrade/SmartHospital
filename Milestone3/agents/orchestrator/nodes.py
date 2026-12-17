"""Graph nodes (06 7.2). Sync nodes: agent calls go through the persistent loop thread (clients/inprocess.py)."""
from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import yaml
from langchain_core.runnables import RunnableConfig

import guardrails as gr
from agents.base.models import AgentRequest, AgentResult, Turn
from agents.orchestrator import approvals, memory, router
from agents.orchestrator.clients.inprocess import get_loop
from agents.orchestrator.execute import execute_decision
from agents.orchestrator.models import TokenUsage
from agents.orchestrator.state import ChatState, blank_usage
from common import config as sh_config
from common import logging as shlog
from common import metrics
from common.audit import write_audit
from common.db import session_scope, utcnow
from common.errors import AppError
from common.mcp.types import Caller
from common.telemetry import start_span

log = shlog.get_logger("orchestrator")
CONSENT_TEXT = "AI assistance is switched off for your record. Please contact the hospital front desk."
ROLE_TEXT = "This assistant cannot help with that request for your role."
BUDGET_AGENTS_NONE = "orchestrator"


def _token(cfg: RunnableConfig) -> str:
    return ((cfg or {}).get("configurable") or {}).get("token", "")


def _caller(state: ChatState, cfg: RunnableConfig) -> Caller:
    c = dict(state["caller"])
    return Caller(sub=c["sub"], role=c["role"], patient_id=c.get("patient_id"), doctor_id=c.get("doctor_id"),
                  scopes=c.get("scopes") or [], token=_token(cfg))


def _block(state: ChatState, rule: str, text: str, **extra) -> dict:
    return {"status": "BLOCKED", "block": {"rule": rule, "reason": text}, "reply": text, **extra}


class Nodes:
    def __init__(self, svc):
        self.svc = svc

    # ------------------------------------------------------------------ input_guard
    def input_guard(self, state: ChatState, config: RunnableConfig) -> dict:
        if state.get("trigger", "chat") != "chat":
            return {"status": "RUNNING"}
        msg = state.get("message") or ""
        caller = state["caller"]
        role, pid = caller["role"], caller.get("patient_id")
        with start_span("agent.run", {"agent": "orchestrator", "mode": "inprocess", "run_id": state.get("run_id")}):
            r = gr.check_rate_limit(caller["sub"], sh_config.get_int("RATE_LIMIT_PER_MIN", 30))
            if r.blocked:
                return _block(state, r.rule, r.message)
            if role == "patient" and pid:
                ok = self.svc.rest.ai_consent(pid, _token(config))
                if ok is False:
                    return _block(state, "consent_required", CONSENT_TEXT)
            rf = gr.red_flag_check(msg, agent="orchestrator")
            if rf.blocked:
                req = {"action_kind": "triage_red_flag_ack", "required_role": "nurse",
                       "patient_id": pid or (state.get("context") or {}).get("patient_id"),
                       "draft_ref": ",".join(rf.matched), "draft": {"matched": rf.matched, "category": rf.category},
                       "allowed_decisions": ["approve", "reject"]}
                tid = self.svc.create_task(state, "orchestrator", req)
                return {"status": "ESCALATED", "red_flag": True, "approval_task_id": tid, "reply": rf.message,
                        "agent_state": None,
                        "escalation": {"reason": rf.category or "red_flag", "notified_role": "nurse",
                                       "emergency_guidance": rf.message}}
            for g in (gr.screen_injection(msg, mode="user", agent="orchestrator"),
                      gr.check_scope_input(msg, role, pid, agent="orchestrator"),
                      gr.diagnosis_input_check(msg, agent="orchestrator") if role == "patient" else gr.passed(
                          "diagnosis_language", "input")):
                if g.blocked:
                    return _block(state, g.rule, g.message or gr.REFUSAL_INJECTION)
        pref_upd = memory.detect_preference(msg) if role == "patient" else None
        return {"status": "RUNNING", "preference_update": pref_upd, "preference_saved": False}

    @staticmethod
    def after_input_guard(state: ChatState) -> str:
        return "audit" if state.get("status") in ("BLOCKED", "ESCALATED", "PENDING_APPROVAL") else "route"

    # ------------------------------------------------------------------ route
    def route(self, state: ChatState, config: RunnableConfig) -> dict:
        if state.get("trigger", "chat") != "chat" and state.get("agent"):
            return {"intent": state.get("intent") or "event"}  # event/schedule/chain runs bypass routing
        msg, caller = state.get("message") or "", state["caller"]
        role = caller["role"]
        ctx = router.find_ids(msg, state.get("context") or {})
        if role == "patient":
            ctx["patient_id"] = caller.get("patient_id")
        intent = None
        if state.get("agent_state") and state.get("agent"):
            if router.STOP.match(gr.norm(msg)):
                return {"status": "COMPLETED", "agent_state": None, "reply": "Okay, I have cancelled that request.",
                        "agent": None, "skill": None, "context": ctx}
            ag, sk = state["agent"], state["skill"]
            intent = next((i for i in router.INTENTS if i.agent == ag and i.skill == sk), None)
        if intent is None:
            intent = router.match_intent(msg)
            if intent is not None and role not in intent.roles:
                return _block(state, "role_not_allowed", ROLE_TEXT, context=ctx)
        if intent is None and role in router.SINGLE_INTENT:
            intent = router.BY_NAME[router.SINGLE_INTENT[role]]
        if intent is None:
            intent = self._llm_route(state, role, msg)
        if intent is None:
            caps = router.CAPABILITIES.get(role, "supported hospital requests")
            return {"status": "COMPLETED", "reply": f"I can help with: {caps}. Please tell me what you need.",
                    "agent": None, "skill": None, "context": ctx}
        g = gr.check_role(intent.agent, role)
        if g.blocked:
            return _block(state, "role_not_allowed", ROLE_TEXT, context=ctx)
        # context needed
        if intent.needs and not ctx.get(intent.needs):
            if intent.name == "discharge_summary" and ctx.get("admission_id"):
                try:
                    enc = self.svc.rest.encounter_for_admission(ctx["admission_id"], _token(config))
                except AppError:
                    enc = None
                if enc:
                    ctx["encounter_id"] = enc
            if not ctx.get(intent.needs):
                return {"status": "COMPLETED", "agent": None, "skill": None, "context": ctx,
                        "reply": f"Please provide the {intent.label} (context.{intent.needs})."}
        if intent.name in ("book", "reschedule", "cancel") and role == "receptionist" and not ctx.get("patient_id"):
            pass  # the concierge asks "Which patient is this for?" itself (phase need_patient)
        remaining = self.svc.budget_remaining(intent.agent)
        b = gr.check_token_budget(intent.agent, remaining)
        if b.blocked:
            return _block(state, "token_budget", b.message, context=ctx)
        return {"intent": intent.name, "agent": intent.agent, "skill": intent.skill, "context": ctx,
                "agent_input": self._input_for(intent, msg, ctx)}

    def _llm_route(self, state, role, msg):
        allowed = router.allowed_intents(role)
        if not allowed or sh_config.get("LLM_MODE", "real") == "off":
            return None
        step = yaml.safe_load((__import__("pathlib").Path(__file__).parent / "prompts" / "router_v1.yaml")
                              .read_text(encoding="utf-8"))["skills"]["route"]["steps"]["route"]
        system = step["system"].replace("{{", "{").replace("}}", "}")
        user = step["user"].format_map({"allowed": json.dumps([i.name for i in allowed]),
                                        "message": gr.wrap_data(msg[:500])})
        try:
            r = get_loop().run(self.svc.llm.structured(router.IntentChoice, system=system, user=user,
                                                       agent="orchestrator", max_tokens=step["max_tokens"]), 30)
        except Exception:  # noqa: BLE001
            return None
        v = r.value
        name, conf = getattr(v, "intent", "other"), getattr(v, "confidence", 0.0)
        if name in {i.name for i in allowed} and float(conf or 0) >= 0.5:
            return router.BY_NAME[name]
        return None

    @staticmethod
    def _input_for(intent: router.Intent, msg: str, ctx: dict) -> dict:
        a, s = intent.agent, intent.skill
        pid = ctx.get("patient_id")
        if a == "concierge":
            d = {"message": msg}
            if s != "faq":
                d["patient_id"] = pid
            if s in ("reschedule", "cancel"):
                d["appointment_id"] = ctx.get("appointment_id")
            return {k: v for k, v in d.items() if v is not None}
        if a == "triage":
            d = {"symptom_text": msg, "age_years": None, "sex": None, "patient_id": pid,
                 "encounter_id": ctx.get("encounter_id"), "vitals": None, "save_note": False}
            return d
        if a == "clinical_docs":
            return {k: v for k, v in {"encounter_id": ctx.get("encounter_id"), "patient_id": pid,
                                      "admission_id": ctx.get("admission_id")}.items() if v}
        if a == "lab_results":
            return {k: v for k, v in {"order_id": ctx.get("order_id"), "patient_id": pid}.items() if v}
        if a == "pharmacy_safety":
            return {k: v for k, v in {"prescription_id": ctx.get("prescription_id"), "patient_id": pid}.items() if v}
        if a == "billing_insurance":
            return {k: v for k, v in {"invoice_id": ctx.get("invoice_id"), "patient_id": pid}.items() if v}
        return {}

    @staticmethod
    def after_route(state: ChatState) -> str:
        if state.get("status") in ("BLOCKED", "COMPLETED", "FAILED") or not state.get("agent"):
            return "audit"
        if state.get("chain") == "ops_brief":
            return "audit"
        return "agent"

    # ------------------------------------------------------------------ agent
    def agent(self, state: ChatState, config: RunnableConfig) -> dict:
        agent, skill = state["agent"], state["skill"]
        msgs = state.get("messages") or []
        hist = [Turn(role=m["role"], text=m["text"]) for m in msgs[-6:] if m.get("text")]
        caller_obj = _caller(state, config)
        prefs = memory.get_preferences(self.svc.sf, caller_obj.patient_id) if caller_obj.role == "patient" else None
        req = AgentRequest(agent=agent, skill=skill, input=state.get("agent_input") or {}, caller=caller_obj,
                           conversation_id=state.get("conversation_id"), run_id=state["run_id"],
                           correlation_id=state["correlation_id"], traceparent=state.get("traceparent"),
                           trigger=state.get("trigger") or "chat", history=hist, state=state.get("agent_state"),
                           preferences=prefs, budget_remaining_tokens=self.svc.budget_remaining(agent))
        res: AgentResult | None = None
        err: AppError | None = None
        retries = sh_config.get_int("A2A_RETRIES", 1)
        for attempt in range(retries + 1):
            try:
                res = self.svc.agents.run(agent, req)
                err = None
                break
            except AppError as e:
                err = e
                if e.code in ("DEP_UNAVAILABLE", "DEP_TIMEOUT") and attempt < retries:
                    time.sleep(sh_config.get_float("AGENT_RETRY_PAUSE_SEC", 1.0))
                    continue
                break
            except Exception:  # noqa: BLE001
                err = AppError("agent call failed", code="INTERNAL_ERROR")
                break
        if res is None:
            return {"status": "FAILED", "attempts": retries, "error": {"code": err.code if err else "INTERNAL_ERROR",
                                                                        "message": err.message if err else "agent failed"},
                    "reply": "The assistant is temporarily unavailable. Please try again later."}
        d = res.model_dump(mode="json")
        out: dict[str, Any] = {"agent_result": d, "usage": _sum_usage(state.get("usage"), d.get("usage")),
                               "reply": res.reply, "citations": [{"title": c["title"], "url": c["url"]} for c in d["citations"]]}
        r = res.result or {}
        out["options"] = r.get("options")
        out["pending_confirmation"] = r.get("pending_confirmation")
        if res.status == "COMPLETED":
            out["agent_state"] = res.state
            out["approval_request"] = d.get("approval_request")
            out["status"] = "RUNNING"
        elif res.status == "ESCALATED":
            out["status"] = "ESCALATED"
            out["red_flag"] = True
            out["agent_state"] = None
            e = d.get("escalation") or {}
            out["escalation"] = {"reason": e.get("category", "red_flag"), "notified_role": "nurse",
                                 "emergency_guidance": e.get("message") or res.reply or ""}
            ar = d.get("approval_request")
            if ar and ar.get("action_kind") == "triage_red_flag_ack":
                out["approval_task_id"] = self.svc.create_task(state, agent, ar)
        elif res.status == "BLOCKED":
            b = d.get("block") or {}
            out["status"] = "BLOCKED"
            out["block"] = {"rule": b.get("rule", "unknown"), "reason": b.get("message") or res.reply or ""}
            out["agent_state"] = state.get("agent_state")
        else:
            e = res.error or {"code": "INTERNAL_ERROR", "message": "agent failed"}
            out["status"] = "FAILED"
            out["error"] = e
            out["reply"] = out["reply"] or "The assistant could not complete that request."
        return out

    @staticmethod
    def after_agent(state: ChatState) -> str:
        if state.get("status") == "RUNNING" and (state.get("agent_result") or {}).get("status") == "COMPLETED":
            return "output_guard"
        return "audit"

    # ------------------------------------------------------------------ output_guard
    def output_guard(self, state: ChatState, config: RunnableConfig) -> dict:
        reply = state.get("reply")
        role = state["caller"]["role"]
        if reply:
            g = gr.check_pii_leak(reply, None, agent="orchestrator")
            if not g.blocked and role == "patient":
                g = gr.diagnosis_filter(reply, agent="orchestrator", stage="output")
            if g.blocked:
                return _block(state, g.rule, g.message or gr.REFUSAL_GENERIC, agent_state=None)
        req = state.get("approval_request")
        if req:
            if not approvals.check_request(req):
                return {"status": "FAILED", "error": {"code": "INTERNAL_ERROR", "message": "approval request mismatch"},
                        "needs_approval": False}
            tid = self.svc.create_task(state, state["agent"], req)
            return {"needs_approval": True, "approval_task_id": tid, "status": "PENDING_APPROVAL"}
        return {"needs_approval": False, "status": "COMPLETED"}

    @staticmethod
    def after_output_guard(state: ChatState) -> str:
        if state.get("needs_approval"):
            return "approval"
        if state.get("preference_update"):
            return "execute"
        return "audit"

    # ------------------------------------------------------------------ approval (runs only after resume)
    def approval(self, state: ChatState, config: RunnableConfig) -> dict:
        d = state.get("decision")
        req = state.get("approval_request")
        if not d or not req or d.get("decision") not in (req.get("allowed_decisions") or ()):
            raise AppError("no valid decision", code="INVALID_STATE")
        t = approvals.get_task(self.svc.sf, state["approval_task_id"])
        if t is None or t.status != "pending":
            raise AppError("task is not pending", code="INVALID_STATE")
        if d.get("edited_text") and approvals.TEXT_KINDS and req["action_kind"] in approvals.TEXT_KINDS:
            req = {**req, "draft": {**(req.get("draft") or {}), "text": d["edited_text"]}}
        return {"approval_request": req}

    def execute(self, state: ChatState, config: RunnableConfig) -> dict:
        d, req = state.get("decision"), state.get("approval_request")
        out: dict[str, Any] = {}
        if d and req:
            with start_span("agent.run", {"agent": "orchestrator", "mode": "execute"}):
                res = execute_decision(self.svc.rest, req, d, _token(config), state.get("context") or {},
                                       state.get("correlation_id") or "c-orchestrator")
            out["execute_result"] = res
        else:
            out["execute_result"] = {"service": "none", "operation": "none", "ref": None, "status": "skipped"}
        pref = state.get("preference_update")
        caller = state.get("caller") or {}
        if pref and caller.get("role") == "patient" and caller.get("patient_id") and not d:
            out["preference_saved"] = memory.save_preference(
                self.svc.sf, self.svc.rest, caller["patient_id"], _token(config), pref, state.get("run_id") or ""
            )
        return out

    # ------------------------------------------------------------------ audit
    def audit(self, state: ChatState, config: RunnableConfig) -> dict:
        status = state.get("status") or "COMPLETED"
        if status == "RUNNING":
            status = "COMPLETED"
        c = state["caller"]
        user = SimpleNamespace(sub=c["sub"], role=c["role"], via_agent="orchestrator")
        with session_scope(self.svc.sf) as s:
            outcome = "failure" if status == "FAILED" else "success"
            write_audit(s, user, "write", ("agent_run", state.get("run_id")), purpose="agent_run", outcome=outcome,
                        via="orchestrator")
            if state.get("block"):
                write_audit(s, user, "deny", ("guardrail", state.get("run_id")),
                            purpose=f"guardrail:{state['block']['rule']}"[:48], outcome="failure", via="orchestrator")
            if state.get("escalation"):
                write_audit(s, user, "write", ("guardrail", state.get("run_id")), purpose="guardrail:red_flag",
                            via="orchestrator")
            if state.get("decision"):
                req = state.get("approval_request") or {}
                write_audit(s, user, "write", ("approval", state.get("approval_task_id")),
                            purpose=f"approval:{req.get('action_kind', '')}"[:48], via="orchestrator")
            u = state.get("usage") or {}
            n = int(u.get("tokens_prompt", 0)) + int(u.get("tokens_completion", 0))
            if n and state.get("agent"):
                today = datetime.now(UTC).date()
                row = s.get(TokenUsage, (today, state["agent"]))
                if row is None:
                    s.add(TokenUsage(day=today, agent=state["agent"], tokens=n, updated_at=utcnow()))
                else:
                    row.tokens += n
                    row.updated_at = utcnow()
        if not state.get("agent_result") and status in ("BLOCKED", "ESCALATED"):
            metrics.add("sh.agent.runs", agent="orchestrator", status="blocked")
        reply = state.get("reply")
        if state.get("preference_saved") and reply:
            reply = f"{reply} I have saved your preference."
        st = {**state, "status": status, "reply": reply}
        return {"status": status, "reply": reply, "response": self.svc.assemble(st)}


def _sum_usage(a: dict | None, b: dict | None) -> dict:
    out = dict(a or blank_usage())
    for k, v in (b or {}).items():
        out[k] = int(out.get(k, 0)) + int(v or 0)
    return out
