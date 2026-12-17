"""Fixed KQL registry for query_metrics (06 2.2): no free KQL. Keys = the 21 custom metrics + 3 derived views."""
from __future__ import annotations

from common import metrics

# key -> {kql (template with {name} {w}), agg, split_by}
REGISTRY: dict[str, dict] = {}
for _i, (_name, _spec) in enumerate(metrics.METRICS.items()):
    if _i >= 21:
        break
    _split = list(_spec.dims)
    _by = (" by " + ", ".join(f"tostring(Properties.{d})" for d in _split)) if _split else ""
    REGISTRY[_name] = {
        "kql": ("AppMetrics | where Name == '{name}' | where TimeGenerated > ago({w}m) | "
                "summarize value=" + ("avg(Sum/ItemCount)" if _spec.kind == "gauge" else "sum(Sum)") + _by),
        "agg": "avg" if _spec.kind == "gauge" else "sum", "split_by": _split, "name": _name}

REGISTRY["failure_rate"] = {
    "kql": ("AppRequests | where TimeGenerated > ago({w}m) | summarize value=todouble(countif(Success == false))"
            "/count() by service=AppRoleName"), "agg": "ratio", "split_by": ["service"], "name": "failure_rate"}
REGISTRY["p95_latency"] = {
    "kql": ("AppRequests | where TimeGenerated > ago({w}m) | summarize value=percentile(DurationMs, 95) "
            "by service=AppRoleName"), "agg": "p95", "split_by": ["service"], "name": "p95_latency"}
REGISTRY["agent_runs"] = {
    "kql": ("AppMetrics | where Name == 'sh.agent.runs' | where TimeGenerated > ago({w}m) | "
            "summarize value=sum(Sum) by agent=tostring(Properties.agent), status=tostring(Properties.status)"),
    "agg": "sum", "split_by": ["agent", "status"], "name": "agent_runs"}


def build_kql(name: str, window_minutes: int) -> str:
    e = REGISTRY[name]
    return e["kql"].format(name=e["name"], w=int(window_minutes))


async def azure_runner(kql: str, window_minutes: int) -> list[dict]:
    """Default runner: Azure Monitor Logs (LogsQueryClient) on LAW_WORKSPACE_ID. Raises on any failure."""
    import asyncio
    from datetime import timedelta

    from azure.identity import DefaultAzureCredential
    from azure.monitor.query import LogsQueryClient

    from common import config
    ws = config.get("LAW_WORKSPACE_ID")
    if not ws:
        raise RuntimeError("LAW_WORKSPACE_ID not set")

    def _go():
        c = LogsQueryClient(DefaultAzureCredential())
        r = c.query_workspace(ws, kql, timespan=timedelta(minutes=window_minutes))
        out = []
        for t in r.tables:
            cols = list(t.columns)
            out.extend({str(k): v for k, v in zip(cols, row)} for row in t.rows)
        return out
    return await asyncio.to_thread(_go)
