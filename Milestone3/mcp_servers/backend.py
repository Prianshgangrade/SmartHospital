"""Shared REST helper of the MCP servers: forwards the caller bearer, X-Via-Agent, X-Correlation-Id (06 2.1 step 7)."""
from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from common import config
from common.http import ServiceClient
from common.mcp.server import CALL_CTX
from common.mcp.types import Caller

_clients: dict[str, ServiceClient] = {}
_transport: Any = None


def set_transport(transport: Any) -> None:
    """Tests: route every backing call through httpx.MockTransport."""
    global _transport
    _transport = transport
    _clients.clear()


def client(env: str, default: str, name: str) -> ServiceClient:
    if name not in _clients:
        _clients[name] = ServiceClient(config.get(env, default), name=name, transport=_transport)
    return _clients[name]


def idem_key(tool: str, args: dict) -> str:
    ctx = CALL_CTX.get()
    body = {k: v for k, v in args.items() if k != "confirmed"}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{ctx.get('correlation_id')}:{tool}:{canon}"))


async def rest(c: ServiceClient, method: str, path: str, caller: Caller, *, params: dict | None = None,
               body: Any = None, idem: str | None = None, raw: bool = False):
    """Call the backing service with the caller's bearer. Raises AppError(code from the service) on non-2xx."""
    ctx = CALL_CTX.get()
    headers = {"X-Via-Agent": ctx.get("agent") or "unknown"}
    if ctx.get("correlation_id"):
        headers["X-Correlation-Id"] = ctx["correlation_id"]
    if idem:
        headers["Idempotency-Key"] = idem
    params = {k: v for k, v in (params or {}).items() if v is not None}

    def go():
        r = c.request(method, path, json=body, params=params or None, headers=headers, token=caller.token or None)
        return r, c._data(r)
    resp, data = await asyncio.to_thread(go)
    return (resp, data) if raw else data
