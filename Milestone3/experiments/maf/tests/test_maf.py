"""Tests for optional MAF Operations Agent track (06 9.2)."""
from __future__ import annotations

import asyncio

from agents.base import FakeLLM
from agents.base.models import AgentRequest
from common.mcp import Caller, StubToolClient
from common.mcp.types import ToolResult
from experiments.maf.operations_agent import MafOperationsAgent, get_operations_agent


def test_MAF_operations_contract_matches_plain():
    tools = StubToolClient({
        "operations_metrics.get_occupancy": ToolResult(
            ok=True,
            data={"occupancy_ratio": 0.9, "wards": [{"name": "ICU", "occupancy_ratio": 0.9, "occupied": 9, "total": 10}]},
            meta={"source": {"kind": "service_api", "ref": "GET /v1/beds/occupancy"}},
        ),
        "operations_metrics.get_waiting_times": ToolResult(
            ok=True,
            data={"overall": {"checked_in": 10, "waiting_now": 2, "avg_wait_min": 10.0, "p90_wait_min": 20.0, "no_show_rate": 0.1}, "no_show_risk": []},
            meta={"source": {"kind": "service_api", "ref": "GET /v1/appointments/waiting-times"}},
        ),
    })
    ag = MafOperationsAgent(llm=FakeLLM({"BriefText": {"narrative": "Occupancy is 90%.", "recommendations": ["Add ICU shift."]}}), tools=tools)
    assert "operations_metrics.get_occupancy" in ag.build_maf_tools()
    res = asyncio.run(ag.run(AgentRequest(
        agent="operations", skill="surge_check", input={"window_hours": 24},
        caller=Caller(sub="U-AD1", role="administrator"),
    )))
    assert res.status == "COMPLETED" and res.result["surge"]["active"] is True
    assert get_operations_agent(tools=tools) is not None
