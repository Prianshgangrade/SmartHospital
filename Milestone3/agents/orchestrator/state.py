"""ChatState (06 7.1): checkpointed; the JWT is never stored (it travels in config['configurable']['token'])."""
from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class ChatState(TypedDict, total=False):
    conversation_id: str
    run_id: str
    correlation_id: str
    traceparent: str | None
    caller: dict                       # sub, role, patient_id, doctor_id, scopes (no token)
    trigger: str                       # chat | event | schedule
    message: str
    messages: Annotated[list, operator.add]
    context: dict
    intent: str | None
    agent: str | None
    skill: str | None
    agent_input: dict | None           # set by event/schedule/chain runs (bypass routing)
    agent_state: dict | None
    red_flag: bool
    block: dict | None
    escalation: dict | None
    agent_result: dict | None
    reply: str | None
    options: list | None
    pending_confirmation: dict | None
    citations: list
    needs_approval: bool
    approval_request: dict | None
    approval_task_id: str | None
    decision: dict | None
    execute_result: dict | None
    preference_update: dict | None
    preference_saved: bool
    usage: dict
    attempts: int
    status: str
    error: dict | None
    chain: str | None
    skip_agent: bool
    response: dict | None


class OpsState(TypedDict, total=False):
    run_id: str
    correlation_id: str
    caller: dict
    trigger: str
    window_hours: int
    window_from: str
    window_to: str
    figures: Annotated[list, operator.add]
    missing: Annotated[list, operator.add]
    warnings: Annotated[list, operator.add]
    composed: dict | None
    status: str
    error: dict | None
    brief: dict | None


def blank_usage() -> dict[str, Any]:
    return {"llm_calls": 0, "tokens_prompt": 0, "tokens_completion": 0, "tool_calls": 0, "rag_calls": 0}
