import asyncio

import httpx

from common.mcp import Caller, LocalToolClient
from mcp_servers.operations_metrics_mcp import queries
from mcp_servers.operations_metrics_mcp.server import make_server

OCC = {"total_beds": 10, "occupied": 8, "occupancy_ratio": 0.8, "wards": []}


def handler(request: httpx.Request) -> httpx.Response:
    assert request.headers["authorization"] == "Bearer tok"
    assert request.headers["x-via-agent"] == "operations"
    p = request.url.path
    if p == "/v1/beds/occupancy":
        return httpx.Response(200, json=OCC)
    if p == "/v1/appointments/waiting-times":
        return httpx.Response(200, json={"overall": {"p90_wait_min": 12}, "departments": [], "no_show_risk": []})
    if p == "/v1/stock":
        assert request.url.params["below_reorder"] == "true"
        return httpx.Response(200, json={"items": [{"drug_id": "D1", "name": "x", "on_hand": 1, "reorder_level": 5}], "total": 1})
    return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "nope"}})


async def fake_runner(kql, w):
    return [{"service": "a", "value": 0.1}]


def _client():
    srv = make_server(transport=httpx.MockTransport(handler), runner=fake_runner)
    return LocalToolClient({"operations_metrics": srv}), srv


def call(tool, args, role="administrator"):
    c, _ = _client()
    caller = Caller(sub="u", role=role, token="tok", scopes=[])
    return asyncio.run(c.call("operations_metrics", tool, args, caller=caller, agent="operations", correlation_id="c-1"))


def test_four_tools_pass_through_with_source():
    r = call("get_occupancy", {})
    assert r.ok and r.data["occupancy_ratio"] == 0.8 and r.meta["source"]["ref"] == "GET /v1/beds/occupancy"
    r = call("get_waiting_times", {"from_": "2026-01-01T00:00:00Z"})
    assert r.ok and r.meta["source"]["kind"] == "service_api"
    r = call("get_stock_alerts", {"limit": 5})
    assert r.ok and r.data["total"] == 1
    r = call("query_metrics", {"name": "failure_rate", "window_minutes": 60})
    assert r.ok and r.data["rows"] == [{"dims": {"service": "a"}, "value": 0.1}]
    assert r.meta["source"] == {"kind": "monitor_query", "ref": "query:failure_rate@60m"}


def test_unknown_metric_role_and_registry():
    assert call("query_metrics", {"name": "free kql"}).error.code == "VALIDATION_ERROR"
    assert call("get_occupancy", {}, role="doctor").error.code == "AUTH_FORBIDDEN"
    assert len([k for k in queries.REGISTRY if k.startswith("sh.")]) == 21 and "agent_runs" in queries.REGISTRY


def test_workspace_down_is_dep_unavailable():
    async def boom(kql, w):
        raise RuntimeError("x")
    srv = make_server(transport=httpx.MockTransport(handler), runner=boom)
    c = LocalToolClient({"operations_metrics": srv})
    r = asyncio.run(c.call("operations_metrics", "query_metrics", {"name": "p95_latency"},
                           caller=Caller(sub="u", role="administrator", token="t"), agent="operations", correlation_id="c"))
    assert r.error.code == "DEP_UNAVAILABLE"
