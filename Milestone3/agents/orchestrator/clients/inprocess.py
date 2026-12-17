"""AgentClient for AGENT_MODE=inprocess: lazy import of agents.<name>.agent.<Name>Agent, one persistent event loop
thread so cached async HTTP/LLM clients stay valid across calls (the graph itself is sync)."""
from __future__ import annotations

import asyncio
import importlib
import threading
from collections.abc import Callable
from typing import Any

from agents.base.models import AgentRequest, AgentResult
from common import config
from common.errors import DepTimeoutError, DepUnavailableError

AGENTS = ("concierge", "triage", "clinical_docs", "lab_results", "pharmacy_safety", "billing_insurance", "operations")
SERVER_KEYS = ("appointment", "patient_lite", "emr_read", "lab", "pharmacy", "billing", "operations_metrics")


def class_name(agent: str) -> str:
    return "".join(p.capitalize() for p in agent.split("_")) + "Agent"


class LoopThread:
    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.t = threading.Thread(target=self.loop.run_forever, daemon=True, name="agent-loop")
        self.t.start()

    def run(self, coro, timeout: float | None = None):
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        try:
            return fut.result(timeout)
        except TimeoutError as e:
            fut.cancel()
            raise DepTimeoutError("agent call timed out") from e


_loop: LoopThread | None = None


def get_loop() -> LoopThread:
    global _loop
    if _loop is None:
        _loop = LoopThread()
    return _loop


class InProcessAgentClient:
    """`factories` {agent: callable -> agent instance} overrides lazy import (tests); `tools` = ToolClient."""

    def __init__(self, factories: dict[str, Callable[[], Any]] | None = None, tools: Any = None):
        self.factories = factories or {}
        self.tools = tools
        self._inst: dict[str, Any] = {}

    def available(self, agent: str) -> bool:
        try:
            self.get(agent)
            return True
        except DepUnavailableError:
            return False

    def get(self, agent: str):
        if agent in self._inst:
            return self._inst[agent]
        if agent in self.factories:
            inst = self.factories[agent]()
        else:
            try:
                mod = importlib.import_module(f"agents.{agent}.agent")
                cls = getattr(mod, class_name(agent))
            except (ImportError, AttributeError) as e:
                raise DepUnavailableError(f"agent {agent} is not available") from e
            tools = self.tools
            if tools is None:
                from common.mcp import HttpToolClient
                tools = HttpToolClient()
            inst = cls(tools=tools)
        self._inst[agent] = inst
        return inst

    def run(self, agent: str, request: AgentRequest, timeout: float | None = None) -> AgentResult:
        inst = self.get(agent)
        t = timeout or config.get_float("A2A_TIMEOUT_SEC", 60)
        return get_loop().run(inst.run(request), t)

    def card(self, agent: str) -> dict:
        inst = self.get(agent)
        return {"agent": agent, "skills": sorted(getattr(inst, "skills", {}).keys())}
