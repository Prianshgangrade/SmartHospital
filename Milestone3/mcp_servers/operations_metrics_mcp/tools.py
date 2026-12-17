"""operations-metrics-mcp tools (06 2.2): REST mapping to bd6, ap14, ph8 + fixed-KQL query_metrics. Aggregates only."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

from common import config
from common import logging as shlog
from common.errors import AppError, DepTimeoutError, DepUnavailableError, ValidationAppError
from common.mcp.server import ToolOutput, ToolSpec
from mcp_servers.operations_metrics_mcp import queries

AGENT = "operations"


class Backends:
    """Where the REST services live + optional httpx transport (tests) + KQL runner (tests)."""

    def __init__(self, urls: dict[str, str] | None = None, transport: Any = None, runner: Callable | None = None):
        self.urls = urls or {}
        self.transport = transport
        self.runner = runner or queries.azure_runner

    def url(self, key: str, default_port: int) -> str:
        return (self.urls.get(key) or config.get(f"{key}_URL") or f"http://localhost:{default_port}").rstrip("/")

    async def get(self, key: str, port: int, path: str, caller, params: dict | None = None) -> dict:
        h = {"Authorization": f"Bearer {caller.token}", "X-Via-Agent": AGENT, "X-Agent-Name": AGENT}
        cid = shlog.get_correlation_id()
        if cid:
            h["X-Correlation-Id"] = cid
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=config.get_float("HTTP_TIMEOUT_SEC", 5)) as c:
                r = await c.get(self.url(key, port) + path, params={k: v for k, v in (params or {}).items() if v is not None},
                                headers=h)
        except httpx.TimeoutException as e:
            raise DepTimeoutError("backing service timed out") from e
        except httpx.HTTPError as e:
            raise DepUnavailableError("backing service unreachable") from e
        if r.status_code >= 400:
            err: dict = {}
            try:
                err = (r.json() or {}).get("error") or {}
            except ValueError:
                pass
            raise AppError(err.get("message") or "backing service error", err.get("details") if isinstance(err.get("details"), dict) else None,
                           code=err.get("code") or ("DEP_UNAVAILABLE" if r.status_code >= 500 else "INTERNAL_ERROR"),
                           status=r.status_code)
        return r.json()


def make_tools(b: Backends) -> list[tuple[ToolSpec, Callable]]:
    def spec(name: str, ep: str | None, desc: str) -> ToolSpec:
        return ToolSpec(name=name, roles=["administrator"], service_scope="ops:read", endpoint=ep, description=desc)

    async def get_occupancy(caller, ward_id: str | None = None):
        d = await b.get("BED_WARD", 8109, "/v1/beds/occupancy", caller, {"ward_id": ward_id})
        return ToolOutput(d, {"kind": "service_api", "ref": "GET /v1/beds/occupancy"})

    async def get_waiting_times(caller, from_: str | None = None, to: str | None = None, department_id: str | None = None):
        d = await b.get("APPOINTMENT", 8104, "/v1/appointments/waiting-times", caller,
                        {"from": from_, "to": to, "department_id": department_id})
        return ToolOutput(d, {"kind": "service_api", "ref": "GET /v1/appointments/waiting-times"})

    async def get_stock_alerts(caller, limit: int = 50):
        if not 1 <= limit <= 100:
            raise ValidationAppError("limit out of range")
        d = await b.get("PHARMACY", 8107, "/v1/stock", caller, {"below_reorder": "true", "page_size": limit})
        items = d.get("items", d) if isinstance(d, dict) else d
        items = list(items)[:limit]
        total = d.get("total", len(items)) if isinstance(d, dict) else len(items)
        return ToolOutput({"items": items, "total": total}, {"kind": "service_api", "ref": "GET /v1/stock?below_reorder=true"})

    async def query_metrics(caller, name: str, window_minutes: int = 60):
        if name not in queries.REGISTRY:
            raise ValidationAppError("unknown metric name")
        if not 5 <= window_minutes <= 1440:
            raise ValidationAppError("window_minutes out of range")
        try:
            rows = await b.runner(queries.build_kql(name, window_minutes), window_minutes)
        except AppError:
            raise
        except Exception as e:  # noqa: BLE001
            raise DepUnavailableError("metrics workspace unreachable") from e
        split = queries.REGISTRY[name]["split_by"]
        out = []
        for r in rows:
            dims = {k: str(r.get(k, "")) for k in split}
            out.append({"dims": dims, "value": float(r.get("value", 0) or 0)})
        return ToolOutput({"name": name, "window_minutes": window_minutes, "rows": out},
                          {"kind": "monitor_query", "ref": f"query:{name}@{window_minutes}m"})

    # MCP argument name for "from" is `from_` (python keyword); the REST param is `from`.
    return [
        (spec("get_occupancy", "bd6", "Bed occupancy overall and per ward."), get_occupancy),
        (spec("get_waiting_times", "ap14", "OPD waiting times and no-show risk."), get_waiting_times),
        (spec("get_stock_alerts", "ph8", "Drugs below reorder level."), get_stock_alerts),
        (spec("query_metrics", None, "Aggregate platform metric from the fixed query registry."), query_metrics),
    ]
