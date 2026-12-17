"""LangGraph builders (06 7.2 & 7.7): standard chat/event graph + discharge_b chain."""
from __future__ import annotations

from langgraph.constants import END, START
from langgraph.graph import StateGraph

from agents.orchestrator.chains import discharge_notify_node
from agents.orchestrator.nodes import Nodes
from agents.orchestrator.state import ChatState


def build_chat_graph(nodes: Nodes, checkpointer):
    """Standard graph: input_guard -> route -> agent -> output_guard -> approval (interrupt) -> execute -> audit."""
    g = StateGraph(ChatState)
    g.add_node("input_guard", nodes.input_guard)
    g.add_node("route", nodes.route)
    g.add_node("agent", nodes.agent)
    g.add_node("output_guard", nodes.output_guard)
    g.add_node("approval", nodes.approval)
    g.add_node("execute", nodes.execute)
    g.add_node("audit", nodes.audit)

    g.add_edge(START, "input_guard")
    g.add_conditional_edges("input_guard", nodes.after_input_guard, {"route": "route", "audit": "audit"})
    g.add_conditional_edges("route", nodes.after_route, {"agent": "agent", "audit": "audit"})
    g.add_conditional_edges("agent", nodes.after_agent, {"output_guard": "output_guard", "audit": "audit"})
    g.add_conditional_edges(
        "output_guard",
        nodes.after_output_guard,
        {"approval": "approval", "execute": "execute", "audit": "audit"},
    )
    g.add_edge("approval", "execute")
    g.add_edge("execute", "audit")
    g.add_edge("audit", END)
    return g.compile(checkpointer=checkpointer, interrupt_before=["approval"])


def build_discharge_b_graph(nodes: Nodes, svc, checkpointer):
    """Discharge chain stage B (06 7.7): load -> agent -> output_guard -> notify -> (approval|audit) -> execute -> audit."""
    import guardrails as gr

    def load_discharge_b(state: ChatState) -> dict:
        ctx = state.get("context") or {}
        rem = svc.budget_remaining("billing_insurance")
        b = gr.check_token_budget("billing_insurance", rem)
        if b.blocked:
            return {"status": "BLOCKED", "block": {"rule": b.rule, "reason": b.message}, "reply": b.message}
        return {
            "agent": "billing_insurance",
            "skill": "precheck_claim",
            "intent": "claim_precheck",
            "agent_input": {"invoice_id": ctx.get("invoice_id"), "patient_id": ctx.get("patient_id")},
            "status": "RUNNING",
        }

    def after_load(state: ChatState) -> str:
        return "notify" if state.get("status") == "BLOCKED" else "agent"

    g = StateGraph(ChatState)
    g.add_node("load", load_discharge_b)
    g.add_node("agent", nodes.agent)
    g.add_node("output_guard", nodes.output_guard)
    g.add_node("notify", discharge_notify_node(svc))
    g.add_node("approval", nodes.approval)
    g.add_node("execute", nodes.execute)
    g.add_node("audit", nodes.audit)

    g.add_edge(START, "load")
    g.add_conditional_edges("load", after_load, {"agent": "agent", "notify": "notify"})
    g.add_conditional_edges("agent", nodes.after_agent, {"output_guard": "output_guard", "audit": "notify"})
    g.add_edge("output_guard", "notify")
    g.add_conditional_edges("notify", nodes.after_output_guard, {"approval": "approval", "execute": "execute", "audit": "audit"})
    g.add_edge("approval", "execute")
    g.add_edge("execute", "audit")
    g.add_edge("audit", END)
    return g.compile(checkpointer=checkpointer, interrupt_before=["approval"])
