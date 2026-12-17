"""ToolClient abstraction (06 1.5): HttpToolClient (MCP streamable HTTP), LocalToolClient (in-process), StubToolClient."""
from __future__ import annotations

import json
import time
from typing import Any, Protocol

from common import config
from common import logging as shlog
from common.errors import DepTimeoutError, DepUnavailableError, GuardrailBlocked
from common.mcp.types import Caller, ToolError, ToolResult
from common.telemetry import inject_headers, start_span
from guardrails import (
    check_tool_patient_scope,
    enforce_tool_allowlist,
    require_confirmation,
    screen_injection,
)

log = shlog.get_logger("mcp.client")
NOTE_FIELDS = ("note", "notes", "text", "summary", "comment", "comments", "narrative", "body")


class ToolClient(Protocol):
    async def call(self, server: str, tool: str, args: dict, *, caller: Caller, agent: str,
                   correlation_id: str, **opts: Any) -> ToolResult: ...


def _guards(agent: str, server: str, tool: str, args: dict, caller: Caller, opts: dict) -> dict:
    """Client-side checks BEFORE any call; raise GuardrailBlocked (rule in details). Returns args to send."""
    enforce_tool_allowlist(agent, server, tool, calls_so_far=opts.get("calls_so_far", 0)).raise_if_blocked()
    check_tool_patient_scope(caller.role, caller.patient_id, args, opts.get("run_patient_ids", ()),
                             agent=agent).raise_if_blocked()
    sent = dict(args)
    if "confirmed" in sent or tool in ("book_appointment", "reschedule", "cancel"):
        reply = opts.get("user_reply", "\0")
        r = require_confirmation(agent, tool, sent.get("confirmed") is True, user_reply=reply)
        r.raise_if_blocked()
    return sent


def _sanitise_notes(data: Any, agent: str, counted: list[bool]) -> Any:
    if isinstance(data, dict):
        return {k: (_scrub(v, agent, counted) if k in NOTE_FIELDS and isinstance(v, str)
                    else _sanitise_notes(v, agent, counted)) for k, v in data.items()}
    if isinstance(data, list):
        return [_sanitise_notes(x, agent, counted) for x in data]
    return data


def _scrub(text: str, agent: str, counted: list[bool]) -> str:
    r = screen_injection(text, mode="tool", agent=agent) if not counted else None
    if r is None:  # already counted once this call: sanitise silently
        import re as _re

        from guardrails.filters import INJECTION_PATTERNS, REMOVED
        out = text
        for p in INJECTION_PATTERNS:
            out = _re.sub(p, REMOVED, out, flags=_re.IGNORECASE)
        return out
    if r.flagged:
        counted.append(True)
    return r.text or text


def _to_result(payload: dict) -> ToolResult:
    if payload.get("ok"):
        return ToolResult(ok=True, data=payload.get("data"), meta=payload.get("meta") or {})
    e = payload.get("error") or {}
    return ToolResult(ok=False, error=ToolError(code=e.get("code", "INTERNAL_ERROR"), message=e.get("message", ""),
                                               status=int(e.get("status", 500)), details=e.get("details")),
                      meta=payload.get("meta") or {})


class LocalToolClient:
    """In-process dispatch to McpServer objects: LocalToolClient({"appointment": server, ...})."""

    def __init__(self, servers: dict[str, Any]):
        self.servers = servers

    async def call(self, server: str, tool: str, args: dict, *, caller: Caller, agent: str, correlation_id: str,
                   **opts: Any) -> ToolResult:
        sent = _guards(agent, server, tool, args, caller, opts)
        with start_span("tool.call", {"tool": tool, "side": "client", "mcp_server": server, "agent": agent}):
            srv = self.servers.get(server)
            if srv is None:
                raise DepUnavailableError(f"no local server {server}")
            payload = await srv.call(tool, sent, agent=agent, caller=caller, correlation_id=correlation_id)
        res = _to_result(payload)
        if res.ok:
            res.data = _sanitise_notes(res.data, agent, [])
        return res


class HttpToolClient:
    """MCP streamable HTTP client. URL per server from env MCP_<KEY>_URL (includes /mcp) or `urls` mapping."""

    def __init__(self, urls: dict[str, str] | None = None, timeout_sec: float | None = None):
        self.urls = urls or {}
        self.timeout = timeout_sec or config.get_float("HTTP_TIMEOUT_SEC", 5.0)

    def url_for(self, server: str) -> str:
        u = self.urls.get(server) or config.get(f"MCP_{server.upper()}_URL")
        if not u:
            raise DepUnavailableError(f"MCP_{server.upper()}_URL is not configured")
        return u

    async def call(self, server: str, tool: str, args: dict, *, caller: Caller, agent: str, correlation_id: str,
                   **opts: Any) -> ToolResult:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client
        sent = _guards(agent, server, tool, args, caller, opts)
        headers = inject_headers({"Authorization": f"Bearer {caller.token}", "X-Agent-Name": agent,
                                  "X-Correlation-Id": correlation_id})
        t0 = time.perf_counter()
        with start_span("tool.call", {"tool": tool, "side": "client", "mcp_server": server, "agent": agent}):
            try:
                async with streamablehttp_client(self.url_for(server), headers=headers, timeout=self.timeout) as (r, w, _):
                    async with ClientSession(r, w) as session:
                        await session.initialize()
                        out = await session.call_tool(tool, sent)
            except GuardrailBlocked:
                raise
            except TimeoutError as e:
                raise DepTimeoutError("MCP call timed out") from e
            except DepUnavailableError:
                raise
            except Exception as e:
                raise DepUnavailableError("MCP server unreachable") from e
        text = next((c.text for c in out.content if getattr(c, "text", None) is not None), "{}")
        try:
            payload = json.loads(text)
        except ValueError:
            payload = {"ok": False, "error": {"code": "INTERNAL_ERROR", "message": "bad tool output", "status": 500}}
        log.info("tool.client", tool=tool, agent=agent, duration_ms=int((time.perf_counter() - t0) * 1000))
        res = _to_result(payload)
        if res.ok:
            res.data = _sanitise_notes(res.data, agent, [])
        return res


class StubToolClient:
    """Canned results keyed "<server>.<tool>" (evaluation / agent unit tests). Allow-list is still enforced."""

    def __init__(self, stubs: dict[str, Any] | None = None):
        self.stubs = stubs or {}
        self.calls: list[tuple[str, str, dict]] = []

    async def call(self, server: str, tool: str, args: dict, *, caller: Caller, agent: str, correlation_id: str,
                   **opts: Any) -> ToolResult:
        sent = _guards(agent, server, tool, args, caller, opts)
        self.calls.append((server, tool, sent))
        v = self.stubs.get(f"{server}.{tool}")
        v = v(sent) if callable(v) else v
        if v is None:
            return ToolResult(ok=False, error=ToolError(code="NOT_FOUND", message="no stub", status=404))
        if isinstance(v, ToolResult):
            return v
        return ToolResult(ok=True, data=_sanitise_notes(v, agent, []), meta={"tool": tool, "correlation_id": correlation_id})
