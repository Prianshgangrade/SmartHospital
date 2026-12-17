"""Orchestrator chains (06 7.7): sequential discharge stage B + parallel fan-out operations brief."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from langchain_core.runnables import RunnableConfig
from langgraph.constants import END, START
from langgraph.graph import StateGraph
from langgraph.types import Send

import guardrails as gr
from agents.base.models import AgentRequest
from agents.orchestrator.models import OpsBrief, TokenUsage
from agents.orchestrator.rest import service_token
from agents.orchestrator.state import ChatState, OpsState
from common import config as sh_config
from common import logging as shlog
from common import metrics
from common.audit import write_audit
from common.db import add_failed_work, session_scope, utcnow
from common.errors import AppError
from common.ids import new_id
from common.mcp.types import Caller

log = shlog.get_logger("orchestrator.chains")
FIG_SKILLS = ("occupancy", "waiting_times", "no_show_risk", "stock_alerts", "platform_health")


def build_ops_brief_graph(svc):
    """Parallel fan-out: plan -> Send x5 -> merge -> compose -> output_guard -> store -> audit."""

    def plan(state: OpsState, config: RunnableConfig) -> dict:
        hours = int(state.get("window_hours") or 24)
        now = datetime.now(UTC)
        wfrom = now - timedelta(hours=hours)
        return {
            "window_hours": hours,
            "window_from": wfrom.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "window_to": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": "RUNNING",
        }

    def fanout(state: OpsState):
        return [Send("collect_figure", {**state, "skill": sk}) for sk in FIG_SKILLS]

    def collect_figure(state: dict, config: RunnableConfig) -> dict:
        sk = state["skill"]
        tok = (config.get("configurable") or {}).get("token") or service_token(["ops:read"]) or ""
        c = dict(state.get("caller") or {"sub": "svc:orchestrator", "role": "service", "scopes": ["ops:read"]})
        caller = Caller(sub=c["sub"], role=c["role"], scopes=c.get("scopes") or ["ops:read"], token=tok)
        trig_req = "schedule" if state.get("trigger") == "scheduled" else (
            "event" if state.get("trigger") == "surge_check" else "chat"
        )
        req = AgentRequest(
            agent="operations",
            skill=sk,
            input={"window_hours": state.get("window_hours", 24)},
            caller=caller,
            run_id=state.get("run_id") or new_id("RUN-"),
            correlation_id=state.get("correlation_id") or "c-ops",
            trigger=trig_req,
        )
        try:
            res = svc.agents.run("operations", req, timeout=sh_config.get_float("A2A_TIMEOUT_SEC", 60.0))
        except Exception as exc:  # noqa: BLE001
            return {"figures": [], "missing": [sk], "warnings": [f"branch_error:{sk}:{type(exc).__name__}"]}
        if res.status != "COMPLETED" or not res.result:
            return {"figures": [], "missing": [sk], "warnings": res.warnings}
        figs = list((res.result or {}).get("figures") or [])
        miss = list((res.result or {}).get("missing") or ([] if figs else [sk]))
        return {"figures": figs, "missing": miss, "warnings": res.warnings}

    def merge(state: OpsState, config: RunnableConfig) -> dict:
        if not (state.get("figures") or []):
            return {"status": "FAILED", "error": {"code": "DEP_TIMEOUT", "message": "all operations figure tools failed"}}
        return {"status": "RUNNING"}

    def after_merge(state: OpsState) -> str:
        return "ops_audit" if state.get("status") == "FAILED" else "compose"

    def compose(state: OpsState, config: RunnableConfig) -> dict:
        tok = (config.get("configurable") or {}).get("token") or service_token(["ops:read"]) or ""
        c = dict(state.get("caller") or {"sub": "svc:orchestrator", "role": "service", "scopes": ["ops:read"]})
        caller = Caller(sub=c["sub"], role=c["role"], scopes=c.get("scopes") or ["ops:read"], token=tok)
        trig_brief = state.get("trigger") or "on_demand"
        trig_req = "schedule" if trig_brief == "scheduled" else (
            "event" if trig_brief == "surge_check" else "chat"
        )
        req = AgentRequest(
            agent="operations",
            skill="compose_brief",
            input={
                "figures": state.get("figures") or [],
                "missing": sorted(set(state.get("missing") or [])),
                "window_from": state["window_from"],
                "window_to": state["window_to"],
                "trigger": trig_brief,
            },
            caller=caller,
            run_id=state.get("run_id") or new_id("RUN-"),
            correlation_id=state.get("correlation_id") or "c-ops",
            trigger=trig_req,
            budget_remaining_tokens=svc.budget_remaining("operations"),
        )
        res = svc.agents.run("operations", req)
        if res.status != "COMPLETED" or not res.result:
            return {"status": "FAILED", "error": res.error or {"code": "INTERNAL_ERROR", "message": "compose_brief failed"}}
        u = res.usage.model_dump() if res.usage else {}
        toks = int(u.get("tokens_prompt", 0)) + int(u.get("tokens_completion", 0))
        if toks:
            today = datetime.now(UTC).date()
            with session_scope(svc.sf) as s:
                row = s.get(TokenUsage, (today, "operations"))
                if row is None:
                    s.add(TokenUsage(day=today, agent="operations", tokens=toks, updated_at=utcnow()))
                else:
                    row.tokens += toks
                    row.updated_at = utcnow()
        return {"composed": res.result, "status": "COMPLETED"}

    def ops_output_guard(state: OpsState, config: RunnableConfig) -> dict:
        comp = state.get("composed") or {}
        nar = comp.get("narrative") or ""
        if nar and gr.check_pii_leak(nar, None, agent="orchestrator").blocked:
            return {"status": "BLOCKED", "error": {"code": "GUARDRAIL_BLOCKED", "message": "pii leak"}}
        figs = comp.get("figures") or state.get("figures") or []
        if gr.grounding_operations(figs, agent="orchestrator").blocked:
            return {"status": "BLOCKED", "error": {"code": "GUARDRAIL_BLOCKED", "message": "ungrounded figures"}}
        return {}

    def after_guard(state: OpsState) -> str:
        return "ops_audit" if state.get("status") in ("BLOCKED", "FAILED") else "store"

    def store(state: OpsState, config: RunnableConfig) -> dict:
        comp = state.get("composed") or {}
        surge = comp.get("surge") or {"active": False, "reasons": [], "occupancy_ratio": 0.0, "p90_wait_ms": 0.0}
        figs = comp.get("figures") or []
        recs = comp.get("recommendations") or []
        nar = comp.get("narrative") or ""
        trig = state.get("trigger") or "on_demand"
        bid = new_id("BR-")
        now = utcnow()
        wfrom = datetime.fromisoformat(state["window_from"].replace("Z", "+00:00")).replace(tzinfo=None)
        wto = datetime.fromisoformat(state["window_to"].replace("Z", "+00:00")).replace(tzinfo=None)
        with session_scope(svc.sf) as s:
            s.add(OpsBrief(
                brief_id=bid,
                trigger=trig,
                generated_at=now,
                window_from=wfrom,
                window_to=wto,
                figures_json=json.dumps(figs),
                surge_active=bool(surge.get("active")),
                surge_json=json.dumps(surge),
                occupancy_ratio=float(surge.get("occupancy_ratio") or 0.0),
                p90_wait_ms=int(round(float(surge.get("p90_wait_ms") or 0.0))),
                recommendations_json=json.dumps(recs),
                narrative=nar,
                run_id=state.get("run_id"),
                generated_by_sub=(state.get("caller") or {}).get("sub", ""),
            ))
        brief = {
            "brief_id": bid,
            "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "window": {"from": state["window_from"], "to": state["window_to"]},
            "trigger": trig,
            "figures": figs,
            "surge": surge,
            "recommendations": recs,
            "narrative": nar,
            "ai_generated": True,
        }
        log.info("brief.generated", status="ok", ref=bid)
        if surge.get("active"):
            log.warning("surge.detected", status="active", ref=bid)
        return {"brief": brief, "status": "COMPLETED"}

    def ops_audit(state: OpsState, config: RunnableConfig) -> dict:
        c = state.get("caller") or {"sub": "svc:orchestrator", "role": "service"}
        user = SimpleNamespace(sub=c["sub"], role=c["role"], via_agent="orchestrator")
        with session_scope(svc.sf) as s:
            write_audit(
                s,
                user,
                "write",
                ("ops_brief", (state.get("brief") or {}).get("brief_id")),
                purpose="chain:ops_brief",
                outcome="failure" if state.get("status") in ("FAILED", "BLOCKED") else "success",
                via="orchestrator",
            )
        return {}

    g = StateGraph(OpsState)
    g.add_node("plan", plan)
    g.add_node("collect_figure", collect_figure)
    g.add_node("merge", merge)
    g.add_node("compose", compose)
    g.add_node("ops_output_guard", ops_output_guard)
    g.add_node("store", store)
    g.add_node("ops_audit", ops_audit)
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", fanout, ["collect_figure"])
    g.add_edge("collect_figure", "merge")
    g.add_conditional_edges("merge", after_merge, {"compose": "compose", "ops_audit": "ops_audit"})
    g.add_edge("compose", "ops_output_guard")
    g.add_conditional_edges("ops_output_guard", after_guard, {"store": "store", "ops_audit": "ops_audit"})
    g.add_edge("store", "ops_audit")
    g.add_edge("ops_audit", END)
    return g.compile()


def discharge_notify_node(svc):
    """Stage B2 of discharge chain (06 7.7): send bill_explanation + discharge_instructions (failures -> failed_work)."""

    def notify(state: ChatState, config: RunnableConfig) -> dict:
        ctx = state.get("context") or {}
        pid = ctx.get("patient_id")
        inv_id = ctx.get("invoice_id")
        if not pid or not inv_id:
            return {}
        tok = service_token(["notify:send"]) or (config.get("configurable") or {}).get("token") or ""
        cid = state.get("correlation_id") or "c-adm"
        res_data = (state.get("agent_result") or {}).get("result") or {}
        explanation = str(res_data.get("explanation") or state.get("reply") or f"Invoice {inv_id} is ready.")[:1000]
        ddate = str(ctx.get("discharge_date") or datetime.now(UTC).date().isoformat())

        calls = [
            (
                f"chain-{cid}-notify",
                {
                    "recipient": {"type": "patient", "ref": pid},
                    "template_code": "bill_explanation",
                    "params": {"explanation": explanation},
                    "related": {"type": "invoice", "id": inv_id},
                },
            ),
            (
                f"chain-{cid}-notify-2",
                {
                    "recipient": {"type": "patient", "ref": pid},
                    "template_code": "discharge_instructions",
                    "params": {"discharge_date": ddate},
                    "related": {"type": "invoice", "id": inv_id},
                },
            ),
        ]
        for key, body in calls:
            try:
                svc.rest.notify(tok, body, key)
            except AppError as exc:
                with session_scope(svc.sf) as s:
                    add_failed_work(s, "notification", key, exc.code, detail=exc.message[:300])
                metrics.add("sh.failed_work.open", 1, service="orchestrator", kind="notification")
        return {}

    return notify
