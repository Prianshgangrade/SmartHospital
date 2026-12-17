"""Foundry backend adapter for Billing & Insurance Agent (06 9.1, D40).

Selected via BILLING_BACKEND=foundry. Falls back transparently to the local backend on
missing configuration, timeout, or runtime errors so the contract never breaks.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

import guardrails as gr
from agents.base.base import BaseAgent
from agents.base.models import AgentRequest, AgentResult
from agents.billing_insurance import rules
from agents.billing_insurance.models import BillingOutput
from common import config
from common import logging as shlog
from common.errors import AppError
from common.telemetry import start_span

log = shlog.get_logger("billing.foundry")


class FoundryBackend:
    """Wraps Azure AI Foundry Agent Service calls behind the local AgentResult contract."""

    def __init__(self, local_agent: BaseAgent, client_factory: Any = None):
        self.local = local_agent
        self.client_factory = client_factory

    def _endpoint(self) -> str | None:
        return config.get("FOUNDRY_PROJECT_ENDPOINT")

    def _agent_id(self) -> str | None:
        return config.get("FOUNDRY_AGENT_ID")

    async def _local_fallback(self, req: AgentRequest, reason: str) -> AgentResult:
        log.warning("agent.backend_fallback", agent="billing_insurance", reason=reason, status="fallback")
        res = await BaseAgent.run(self.local, req)
        return res.model_copy(update={"warnings": [*res.warnings, f"backend_fallback:{reason}"]})

    async def _invoke_foundry(self, req: AgentRequest, endpoint: str, agent_id: str) -> dict[str, Any]:
        if self.client_factory is not None:
            return await self.client_factory(req, endpoint, agent_id)
        from azure.ai.projects import AIProjectClient
        from azure.identity import DefaultAzureCredential

        def _sync_call() -> dict[str, Any]:
            client = AIProjectClient(endpoint=endpoint, credential=DefaultAzureCredential())
            inv_id = (req.input or {}).get("invoice_id", "")
            msg = (
                f"Run the claim pre-check and list the findings for invoice {inv_id}."
                if req.skill == "precheck_claim"
                else f"Explain invoice {inv_id} in plain language."
            )
            hdrs = {"Authorization": f"Bearer {req.caller.token}"} if req.caller.token else {}
            thread = client.agents.create_thread()
            client.agents.create_message(thread_id=thread.id, role="user", content=msg)
            run = client.agents.create_and_process_run(
                thread_id=thread.id,
                agent_id=agent_id,
                tool_resources=None,
                extra_headers=hdrs,
            )
            if getattr(run, "status", "") != "completed":
                raise AppError(f"foundry run {getattr(run, 'status', 'failed')}", code="DEP_UNAVAILABLE")
            msgs = list(client.agents.list_messages(thread_id=thread.id))
            text = ""
            for m in msgs:
                if getattr(m, "role", "") == "assistant":
                    parts = getattr(m, "content", []) or []
                    text = " ".join(getattr(getattr(p, "text", None), "value", "") for p in parts).strip()
                    if text:
                        break
            usage = getattr(run, "usage", None)
            return {
                "text": text,
                "tokens_prompt": getattr(usage, "prompt_tokens", 0) if usage else 0,
                "tokens_completion": getattr(usage, "completion_tokens", 0) if usage else 0,
            }

        timeout = config.get_float("FOUNDRY_RUN_TIMEOUT_SEC", 60.0)
        return await asyncio.wait_for(asyncio.to_thread(_sync_call), timeout=timeout)

    async def run(self, req: AgentRequest) -> AgentResult:
        endpoint, agent_id = self._endpoint(), self._agent_id()
        if not endpoint or not agent_id:
            return await self._local_fallback(req, "missing_foundry_config")

        with start_span("agent.run", {"agent": "billing_insurance", "mode": "foundry", "run_id": req.run_id}):
            try:
                raw = await self._invoke_foundry(req, endpoint, agent_id)
                out = await self.local.llm.structured(
                    BillingOutput,
                    system="Convert the Foundry billing agent output into BillingOutput JSON without adding figures.",
                    user=json.dumps(raw),
                    agent="billing_insurance",
                    max_tokens=900,
                )
                val: BillingOutput = out.value
                # Run PII leak check and grounding fallback
                if gr.check_pii_leak(val.explanation, None, agent="billing_insurance").blocked:
                    return await self._local_fallback(req, "pii_leak")
                allowed = {val.invoice_total_minor} | rules.allowed_counts({"lines": []}, len(val.findings))
                if gr.grounding_billing(rules.strip_ids(val.explanation), allowed, agent="billing_insurance").blocked:
                    return await self._local_fallback(req, "ungrounded_foundry")
                return AgentResult(
                    run_id=req.run_id,
                    agent="billing_insurance",
                    skill=req.skill,
                    correlation_id=req.correlation_id,
                    status="COMPLETED",
                    result=val.model_dump(),
                    reply=val.reply,
                    disclaimer=gr.GENERAL_AI_LABEL,
                )
            except Exception as exc:  # noqa: BLE001
                return await self._local_fallback(req, type(exc).__name__)
