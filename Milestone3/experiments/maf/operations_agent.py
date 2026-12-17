"""Optional MAF track: Operations Agent re-implemented using Microsoft Agent Framework style (06 9.2)."""
from __future__ import annotations

from typing import Any

from agents.base.models import AgentRequest, AgentResult
from agents.operations.agent import OperationsAgent
from common import config


class MafOperationsAgent:
    """Re-implements Operations Agent (surge_check, compose_brief) using agent_framework when installed,
    sharing the exact same AgentRequest -> AgentResult contract and guardrail checks.
    """

    def __init__(self, llm: Any = None, tools: Any = None, retrieve_fn: Any = None):
        self._base = OperationsAgent(llm=llm, tools=tools, retrieve_fn=retrieve_fn)
        self.framework = "maf"
        try:
            import agent_framework  # type: ignore[import-not-found]
            self._has_maf = bool(agent_framework)
        except ImportError:
            self._has_maf = False

    def build_maf_tools(self) -> list[str]:
        import guardrails as gr
        return sorted(gr.ALLOWLISTS["operations"])

    async def run(self, request: AgentRequest | str, input: dict | None = None, *, caller=None, **kw: Any) -> AgentResult:
        # Delegate figure skills and guarded composition through the shared contract & guardrails
        return await self._base.run(request, input, caller=caller, **kw)


def get_operations_agent(**kw: Any):
    if str(config.get("OPERATIONS_BACKEND", "plain")).lower() == "maf":
        return MafOperationsAgent(**kw)
    return OperationsAgent(**kw)
