"""OrchestratorService (06 section 7): wires LangGraph graphs, checkpointer, approval lifecycle, chains, memory, and agent clients."""
from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from agents.base.a2a import AGENT_SPECS, build_card
from agents.base.llm import get_llm
from agents.orchestrator import approvals, chains, graph, memory
from agents.orchestrator.clients.a2a import A2AClient
from agents.orchestrator.clients.inprocess import InProcessAgentClient
from agents.orchestrator.inbox import AgentEventInbox  # noqa: F401  (registers table on Base)
from agents.orchestrator.memory import PatientPreference  # noqa: F401  (registers table on Base)
from agents.orchestrator.models import ApprovalTask, Conversation, OpsBrief, Run, TokenUsage
from agents.orchestrator.nodes import Nodes
from agents.orchestrator.rest import Rest
from agents.orchestrator.state import blank_usage
from common import config, metrics
from common import logging as shlog
from common.auth import User
from common.db import session_scope, utcnow
from common.errors import (
    AppError,
    ApprovalExpiredError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
    RuleViolationError,
)
from common.ids import new_id
from common.telemetry import get_tracer, start_span

log = shlog.get_logger("orchestrator.service")


def _iso(d: datetime | None) -> str | None:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ") if d else None


class OrchestratorService:
    def __init__(
        self,
        sf: sessionmaker,
        *,
        rest: Rest | None = None,
        llm: Any = None,
        agents: Any = None,
        checkpointer: Any = None,
        tools: Any = None,
    ):
        self.sf = sf
        self.rest = rest or Rest()
        self.llm = llm or get_llm()
        mode = str(config.get("AGENT_MODE", "inprocess") or "inprocess").lower()
        if agents is not None:
            self.agents = agents
        elif mode == "a2a":
            self.agents = A2AClient()
        else:
            self.agents = InProcessAgentClient(tools=tools)
        self.mode = mode
        self.checkpointer = checkpointer or memory.make_checkpointer()
        self.nodes = Nodes(self)
        self.chat_graph = graph.build_chat_graph(self.nodes, self.checkpointer)
        self.discharge_b_graph = graph.build_discharge_b_graph(self.nodes, self, self.checkpointer)
        self.ops_brief_graph = chains.build_ops_brief_graph(self)
        approvals.register_gauge(self.sf)

    # ------------------------------------------------------------------ helpers
    def budget_remaining(self, agent: str) -> int:
        daily = config.get_int("DAILY_TOKEN_BUDGET", 200000)
        today = datetime.now(UTC).date()
        with session_scope(self.sf) as s:
            row = s.get(TokenUsage, (today, agent))
            used = int(row.tokens) if row else 0
        return max(0, daily - used)

    def create_task(self, state: dict, agent: str, req: dict) -> str:
        return approvals.create_task(
            self.sf,
            run_id=state["run_id"],
            conversation_id=state["conversation_id"],
            agent=agent,
            req=req,
            correlation_id=state.get("correlation_id") or "c-orchestrator",
            traceparent=state.get("traceparent"),
            now=utcnow(),
        )

    def assemble(self, state: dict) -> dict[str, Any]:
        status = state.get("status") or "COMPLETED"
        ar = state.get("agent_result") or {}
        reply = state.get("reply")
        if reply is None and state.get("block"):
            reply = state["block"].get("reason")
        if reply is None and state.get("escalation"):
            reply = state["escalation"].get("emergency_guidance")
        return {
            "conversation_id": state["conversation_id"],
            "run_id": state["run_id"],
            "status": status,
            "agent": state.get("agent"),
            "skill": state.get("skill"),
            "reply": reply,
            "ai_generated": bool(ar or state.get("block") or state.get("escalation") or reply),
            "disclaimer": ar.get("disclaimer"),
            "citations": state.get("citations") or [],
            "options": state.get("options"),
            "pending_confirmation": state.get("pending_confirmation"),
            "approval_task_id": state.get("approval_task_id"),
            "escalation": state.get("escalation"),
            "block": state.get("block"),
            "correlation_id": state.get("correlation_id") or "c-orchestrator",
            "created_at": _iso(utcnow()),
        }

    # ------------------------------------------------------------------ or1: chat
    def chat(
        self,
        user: User,
        message: str,
        *,
        conversation_id: str | None = None,
        context: dict | None = None,
        correlation_id: str = "c-orchestrator",
        traceparent: str | None = None,
    ) -> dict[str, Any]:
        if user.role == "sre":
            raise ForbiddenError("sre role cannot use chat")
        ctx = dict(context or {})
        if user.role == "patient":
            if ctx.get("patient_id") and ctx["patient_id"] != user.patient_id:
                raise ForbiddenError("access denied")
            if user.patient_id:
                ctx["patient_id"] = user.patient_id

        now = utcnow()
        cid = conversation_id or new_id("CV-")
        with session_scope(self.sf) as s:
            conv = s.get(Conversation, cid)
            if conversation_id and conv is None:
                raise NotFoundError("conversation not found")
            if conv is not None and conv.owner_sub != user.sub:
                raise ForbiddenError("conversation belongs to another user")
            if conv is None:
                conv = Conversation(
                    conversation_id=cid,
                    owner_sub=user.sub,
                    owner_role=user.role,
                    patient_id=ctx.get("patient_id"),
                    status="RUNNING",
                    created_at=now,
                    updated_at=now,
                )
                s.add(conv)

        # If paused waiting for approval, return current awaiting status cleanly
        cfg = {"configurable": {"thread_id": cid, "token": user.token or ""}}
        snap = self.chat_graph.get_state(cfg)
        if snap and snap.next and "approval" in snap.next:
            st = dict(snap.values or {})
            st["status"] = "PENDING_APPROVAL"
            return self.assemble(st)

        run_id = new_id("RUN-")
        with session_scope(self.sf) as s:
            s.add(Run(
                run_id=run_id,
                conversation_id=cid,
                owner_sub=user.sub,
                status="RUNNING",
                correlation_id=correlation_id,
                created_at=now,
            ))

        user_msg = {
            "turn": len((snap.values or {}).get("messages") or []) + 1 if snap else 1,
            "role": "user",
            "text": message,
            "run_id": run_id,
            "status": "RUNNING",
            "at": _iso(now),
        }
        init_state: dict[str, Any] = {
            "conversation_id": cid,
            "run_id": run_id,
            "correlation_id": correlation_id,
            "traceparent": traceparent,
            "caller": {
                "sub": user.sub,
                "role": user.role,
                "patient_id": user.patient_id,
                "doctor_id": user.doctor_id,
                "scopes": list(user.scopes),
            },
            "trigger": "chat",
            "message": message,
            "messages": [user_msg],
            "context": ctx,
            "usage": blank_usage(),
            "attempts": 0,
            "status": "RUNNING",
            "block": None,
            "escalation": None,
            "approval_request": None,
            "approval_task_id": None,
            "decision": None,
            "error": None,
            "chain": None,
            "preference_update": None,
            "preference_saved": False,
        }
        final_state = self.chat_graph.invoke(init_state, cfg)
        if final_state.get("chain") == "ops_brief":
            brief = self.generate_brief(
                window_hours=24,
                trigger="on_demand",
                caller=init_state["caller"],
                token=user.token or "",
                correlation_id=correlation_id,
            )
            final_state["status"] = "COMPLETED"
            final_state["reply"] = brief.get("narrative") or "Operations brief generated."
            resp = self.assemble(final_state)
        else:
            resp = final_state.get("response") or self.assemble(final_state)

        status = resp["status"]
        asst_msg = {
            "turn": user_msg["turn"] + 1,
            "role": "assistant",
            "text": resp.get("reply") or "",
            "run_id": run_id,
            "status": status,
            "at": _iso(utcnow()),
        }
        if status != "PENDING_APPROVAL":
            # append assistant turn into checkpoint history (unless awaiting approval interrupt)
            try:
                self.chat_graph.update_state(cfg, {"messages": [asst_msg]}, as_node="audit")
            except Exception:  # noqa: BLE001
                pass

        usage = final_state.get("usage") or {}
        with session_scope(self.sf) as s:
            r = s.get(Run, run_id)
            if r is not None:
                r.agent = resp.get("agent")
                r.skill = resp.get("skill")
                r.status = status
                r.response_json = json.dumps(resp)
                r.tokens_in = int(usage.get("tokens_prompt", 0))
                r.tokens_out = int(usage.get("tokens_completion", 0))
                r.finished_at = utcnow()
            conv = s.get(Conversation, cid)
            if conv is not None:
                conv.status = status
                conv.updated_at = utcnow()

        if status == "FAILED":
            err = final_state.get("error") or {"code": "INTERNAL_ERROR", "message": "agent failed"}
            raise AppError(err.get("message") or "agent failed", code=err.get("code") or "INTERNAL_ERROR")
        return resp

    # ------------------------------------------------------------------ event runs
    def run_event(
        self,
        *,
        agent: str,
        skill: str,
        agent_input: dict,
        context: dict,
        conversation_id: str,
        correlation_id: str,
        traceparent: str | None,
        token: str,
        chain: str | None = None,
        scopes: list[str] | None = None,
    ) -> dict[str, Any]:
        run_id = new_id("RUN-")
        now = utcnow()
        with session_scope(self.sf) as s:
            if s.get(Conversation, conversation_id) is None:
                s.add(Conversation(
                    conversation_id=conversation_id,
                    owner_sub="svc:orchestrator",
                    owner_role="service",
                    patient_id=context.get("patient_id"),
                    status="RUNNING",
                    created_at=now,
                    updated_at=now,
                ))
            s.add(Run(
                run_id=run_id,
                conversation_id=conversation_id,
                owner_sub="svc:orchestrator",
                agent=agent,
                skill=skill,
                status="RUNNING",
                correlation_id=correlation_id,
                created_at=now,
            ))

        cfg = {"configurable": {"thread_id": conversation_id, "token": token}}
        init_state: dict[str, Any] = {
            "conversation_id": conversation_id,
            "run_id": run_id,
            "correlation_id": correlation_id,
            "traceparent": traceparent,
            "caller": {"sub": "svc:orchestrator", "role": "service", "scopes": scopes or []},
            "trigger": "event",
            "message": "",
            "messages": [],
            "context": context,
            "agent": agent,
            "skill": skill,
            "agent_input": agent_input,
            "usage": blank_usage(),
            "attempts": 0,
            "status": "RUNNING",
            "chain": chain,
        }
        g = self.discharge_b_graph if chain == "discharge_b" else self.chat_graph
        final_state = g.invoke(init_state, cfg)
        resp = final_state.get("response") or self.assemble(final_state)
        status = resp["status"]
        with session_scope(self.sf) as s:
            r = s.get(Run, run_id)
            if r:
                r.status = status
                r.response_json = json.dumps(resp)
                r.finished_at = utcnow()
            c = s.get(Conversation, conversation_id)
            if c:
                c.status = status
                c.updated_at = utcnow()
        if status == "FAILED":
            err = final_state.get("error") or {}
            raise AppError(err.get("message") or "event agent failed", code=err.get("code") or "INTERNAL_ERROR")
        return {**resp, "result": (final_state.get("agent_result") or {}).get("result")}

    # ------------------------------------------------------------------ or2 / or3
    def get_conversation(self, user: User, conversation_id: str, limit: int = 50) -> dict[str, Any]:
        with session_scope(self.sf) as s:
            conv = s.get(Conversation, conversation_id)
            if conv is None:
                raise NotFoundError("conversation not found")
            if conv.owner_sub != user.sub:
                raise ForbiddenError("access denied")
            cfg = {"configurable": {"thread_id": conversation_id}}
            snap = self.chat_graph.get_state(cfg)
            msgs = list((snap.values or {}).get("messages") or []) if snap else []
            return {
                "conversation_id": conv.conversation_id,
                "owner_role": conv.owner_role,
                "status": conv.status,
                "created_at": _iso(conv.created_at),
                "updated_at": _iso(conv.updated_at),
                "messages": msgs[-limit:],
            }

    def get_run(self, user: User, run_id: str) -> dict[str, Any]:
        with session_scope(self.sf) as s:
            r = s.get(Run, run_id)
            if r is None:
                raise NotFoundError("run not found")
            if r.owner_sub != user.sub:
                raise ForbiddenError("access denied")
            if r.response_json:
                return json.loads(r.response_json)
            return {
                "conversation_id": r.conversation_id,
                "run_id": r.run_id,
                "status": r.status,
                "agent": r.agent,
                "skill": r.skill,
                "reply": None,
                "ai_generated": False,
                "disclaimer": None,
                "citations": [],
                "correlation_id": r.correlation_id,
                "created_at": _iso(r.created_at),
            }

    # ------------------------------------------------------------------ or6: approval decision
    def decide_approval(
        self,
        user: User,
        task_id: str,
        *,
        decision: str,
        reason: str | None = None,
        edited_text: str | None = None,
    ) -> dict[str, Any]:
        with session_scope(self.sf) as s:
            t = s.get(ApprovalTask, task_id)
            if t is None:
                raise NotFoundError("approval task not found")
            if user.role == "administrator" or user.role != t.required_role:
                raise ForbiddenError("only required role can decide")
            if t.status == "expired":
                raise ApprovalExpiredError("approval task expired")
            if t.status != "pending":
                raise InvalidStateError("task already decided")
            now = utcnow()
            if now >= t.due_at:
                approvals.mark_expired(s, t, now)
                s.commit()
                raise ApprovalExpiredError("approval task expired")

            allowed = json.loads(t.allowed_decisions_json)
            if decision not in allowed:
                raise RuleViolationError("decision not allowed for this action")
            if decision in ("reject", "override") and not (reason and reason.strip()):
                raise RuleViolationError("reason is required")
            if t.action_kind == "pharmacy_warning_decision" and decision == "override" and len((reason or "").strip()) < 10:
                raise RuleViolationError("override reason must be at least 10 characters")
            if edited_text is not None and t.action_kind not in approvals.TEXT_KINDS:
                raise RuleViolationError("edited_text is not allowed for this action")

            conv_id = t.conversation_id
            run_id = t.run_id
            kind = t.action_kind
            agent_name = t.agent
            created_at = t.created_at
            traceparent = t.traceparent

        dec_payload = {
            "decision": decision,
            "reason": reason,
            "edited_text": edited_text,
            "decided_by_sub": user.sub,
            "decided_role": user.role,
        }
        cfg = {"configurable": {"thread_id": conv_id, "token": user.token or ""}}
        snap = self.chat_graph.get_state(cfg)
        use_graph = self.discharge_b_graph if (snap and (snap.values or {}).get("chain") == "discharge_b") else self.chat_graph

        exec_res = {"service": "none", "operation": "none", "ref": None, "status": "skipped"}
        run_status = "ESCALATED" if kind == "triage_red_flag_ack" else "COMPLETED"
        if kind != "triage_red_flag_ack" and snap and snap.next and "approval" in snap.next:
            use_graph.update_state(cfg, {"decision": dec_payload})
            out_state = use_graph.invoke(None, cfg)
            exec_res = out_state.get("execute_result") or exec_res
            run_status = out_state.get("status") or "COMPLETED"
        elif kind != "triage_red_flag_ack":
            # Fallback if task existed without a paused checkpoint
            from agents.orchestrator.execute import execute_decision
            with session_scope(self.sf) as s:
                t = s.get(ApprovalTask, task_id)
                req_dict = {
                    "action_kind": t.action_kind,
                    "draft_ref": t.draft_ref,
                    "draft": json.loads(t.draft_json or "{}"),
                }
            exec_res = execute_decision(self.rest, req_dict, dec_payload, user.token, {})

        decided_at = utcnow()
        outcome = "approved" if decision in ("approve", "override") else "rejected"
        wait_ms = max(0, int((decided_at - created_at).total_seconds() * 1000))
        with session_scope(self.sf) as s:
            t = s.get(ApprovalTask, task_id)
            assert t is not None
            t.status = outcome
            t.decision = decision
            t.reason = reason
            t.decided_by_sub = user.sub
            t.decided_role = user.role
            t.decided_at = decided_at
            t.execute_service = exec_res.get("service")
            t.execute_operation = exec_res.get("operation")
            t.execute_ref = exec_res.get("ref")
            t.execute_status = exec_res.get("status")
            r = s.get(Run, run_id)
            if r:
                r.status = run_status
                r.finished_at = decided_at
            conv = s.get(Conversation, conv_id)
            if conv:
                conv.status = run_status
                conv.updated_at = decided_at
            task_out = approvals.task_dict(t, detail=False)

        metrics.add("sh.agent.approvals", agent=agent_name, outcome=outcome)
        metrics.observe("sh.agent.approval_wait_ms", wait_ms, agent=agent_name)
        start_ns = int(created_at.replace(tzinfo=UTC).timestamp() * 1e9)
        end_ns = int(decided_at.replace(tzinfo=UTC).timestamp() * 1e9)
        with start_span(
            "approval.wait",
            {"agent": agent_name, "role": user.role, "outcome": outcome, "wait_ms": wait_ms},
            start_time=start_ns,
            parent_traceparent=traceparent,
        ) as sp:
            if hasattr(sp, "end"):
                try:
                    _ = get_tracer()
                    _ = end_ns
                except Exception:  # noqa: BLE001
                    pass
        log.info("approval.decided", agent=agent_name, outcome=outcome, ref=task_id, duration_ms=wait_ms)
        return {"task": task_out, "run_status": run_status, "execute": exec_res}

    # ------------------------------------------------------------------ or7..or9: operations briefs
    def generate_brief(
        self,
        *,
        window_hours: int = 24,
        trigger: str = "on_demand",
        caller: dict | None = None,
        token: str | None = None,
        correlation_id: str = "c-ops",
    ) -> dict[str, Any]:
        run_id = new_id("RUN-")
        cfg = {"configurable": {"token": token or ""}}
        res = self.ops_brief_graph.invoke(
            {
                "run_id": run_id,
                "correlation_id": correlation_id,
                "caller": caller or {"sub": "svc:orchestrator", "role": "service", "scopes": ["ops:read"]},
                "trigger": trigger,
                "window_hours": window_hours,
                "figures": [],
                "missing": [],
                "warnings": [],
            },
            cfg,
        )
        if res.get("status") == "FAILED" or not res.get("brief"):
            err = res.get("error") or {"code": "DEP_TIMEOUT", "message": "brief generation failed"}
            raise AppError(err.get("message") or "brief failed", code=err.get("code") or "DEP_TIMEOUT")
        return res["brief"]

    @staticmethod
    def brief_dict(b: OpsBrief) -> dict[str, Any]:
        return {
            "brief_id": b.brief_id,
            "generated_at": _iso(b.generated_at),
            "window": {"from": _iso(b.window_from), "to": _iso(b.window_to)},
            "trigger": b.trigger,
            "figures": json.loads(b.figures_json or "[]"),
            "surge": json.loads(b.surge_json or "{}"),
            "recommendations": json.loads(b.recommendations_json or "[]"),
            "narrative": b.narrative,
            "ai_generated": True,
        }

    def list_agents(self) -> list[dict[str, Any]]:
        out = []
        for k, meta in AGENT_SPECS.items():
            card_url = (
                f"{(config.get(meta['env_url']) or f'http://localhost:{meta['port']}').rstrip('/')}"
                "/.well-known/agent-card.json"
                if self.mode == "a2a"
                else None
            )
            out.append({
                "agent": k,
                "name": meta["card_name"],
                "description": meta["description"],
                "skills": list(meta["skills"].keys()),
                "autonomy": meta["autonomy"],
                "allowed_roles": meta["allowed_roles"],
                "mode": self.mode,
                "card_url": card_url,
            })
        return out

    def agent_card(self, agent: str) -> dict[str, Any]:
        if agent not in AGENT_SPECS:
            raise NotFoundError("unknown agent")
        if self.mode == "a2a":
            return self.agents.card(agent)
        return build_card(agent)

    def token_usage(self, day: date | None = None) -> dict[str, Any]:
        d = day or datetime.now(UTC).date()
        budget = config.get_int("DAILY_TOKEN_BUDGET", 200000)
        with session_scope(self.sf) as s:
            rows = {
                r.agent: r.tokens
                for r in s.scalars(select(TokenUsage).where(TokenUsage.day == d))
            }
        return {
            "day": d.isoformat(),
            "items": [{"agent": k, "tokens": int(rows.get(k, 0)), "budget": budget} for k in AGENT_SPECS],
        }
