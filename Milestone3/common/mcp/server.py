"""make_mcp_server(name, tools): FastMCP server whose every tool wrapper enforces D16 in order:
auth -> agent allow-list -> role (or service scope) -> patient scope -> confirmation -> arg validation -> handler.
Never raises to the MCP layer: returns {ok, data, meta} or {ok:false, error:{code,message,status,details}} (A2).

Usage (see README block at the bottom of this file):

    spec = ToolSpec(name="echo", roles=["patient", "doctor"], patient_arg="patient_id", write=False)
    async def echo(caller, patient_id: str, text: str): return {"text": text}
    srv = make_mcp_server("dummy", [(spec, echo)], allowlists={"concierge": {"dummy.echo"}})
    srv.app            # FastAPI app: /health, /ready, MCP at /mcp  (uvicorn module:app)
    srv.call(...)      # in-process dispatch used by LocalToolClient and tests
"""
from __future__ import annotations

import inspect
import time
import uuid
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError, create_model

from common import logging as shlog
from common import metrics
from common.errors import AppError
from common.mcp.types import Caller, err_envelope, ok_envelope
from common.telemetry import start_span
from guardrails import ALLOWLISTS, CONFIRM_TOOLS, check_tool_patient_scope, require_confirmation

log = shlog.get_logger("mcp")
# agent name + correlation id of the tool call being served (handlers read it to set X-Via-Agent etc.)
CALL_CTX: ContextVar[dict] = ContextVar("mcp_call_ctx", default={})


class ToolSpec(BaseModel):
    name: str
    roles: list[str]                       # 05 1.7 roles
    service_scope: str | None = None       # accepted for role=service when in token scopes, else service refused
    write: bool = False
    confirm: bool = False                  # tool takes `confirmed` (book_appointment, reschedule, cancel)
    endpoint: str | None = None            # endpoint id of 02 (meta.endpoint_id)
    patient_arg: str | None = None         # "patient_id" when the tool has that argument
    description: str = ""


@dataclass
class ToolOutput:
    """Optional handler return wrapper to set meta.source."""
    data: Any
    source: dict | None = None


Handler = Callable[..., Awaitable[Any] | Any]


class McpServer:
    def __init__(self, name: str, tools: list[tuple[ToolSpec, Handler]], allowlists: dict[str, Any] | None = None,
                 authenticate: Callable[[str], Caller] | None = None):
        self.name = name
        self.registry: dict[str, tuple[ToolSpec, Handler, type[BaseModel]]] = {}
        self.allowlists = {a: set(v) for a, v in (allowlists or ALLOWLISTS).items()}
        self.authenticate = authenticate or _default_authenticate
        for spec, handler in tools:
            self.registry[spec.name] = (spec, handler, _args_model(spec.name, handler))
        self._mcp = None
        self._app = None

    # ------------------------------------------------------------------ enforcement core
    async def call(self, tool: str, args: dict[str, Any], *, agent: str, caller: Caller | None = None,
                   token: str | None = None, correlation_id: str | None = None) -> dict:
        """Run one tool call through the enforcement chain. Pass `caller` (local) or `token` (HTTP)."""
        t0 = time.perf_counter()
        cid = correlation_id or shlog.get_correlation_id() or uuid.uuid4().hex[:12]
        meta = {"tool": tool, "endpoint_id": None, "correlation_id": cid, "source": None}
        entry = self.registry.get(tool)
        if entry is None:
            return err_envelope("NOT_FOUND", "unknown tool", 404, None, meta)
        spec, handler, model = entry
        meta["endpoint_id"] = spec.endpoint
        status = "denied"
        with start_span("tool.call", {"tool": tool, "side": "server", "mcp_server": self.name, "agent": agent}) as span:
            try:
                out = await self._enforce_and_run(spec, handler, model, args or {}, agent, caller, token, meta)
                status = "ok" if out.get("ok") else ("denied" if out["error"]["status"] in (401, 403, 422) else "error")
                return out
            finally:
                ms = int((time.perf_counter() - t0) * 1000)
                try:
                    span.set_attribute("status", status)
                    span.set_attribute("duration_ms", ms)
                except Exception:
                    pass
                log.info("tool.called", tool=tool, agent=agent, status=status, duration_ms=ms)

    async def _enforce_and_run(self, spec, handler, model, args, agent, caller, token, meta) -> dict:
        tool = spec.name
        # 1 auth
        if caller is None:
            try:
                caller = self.authenticate(token or "")
            except AppError as e:
                return err_envelope("AUTH_INVALID", "invalid or missing token", 401, {"reason": e.code}, meta)
            except Exception:
                return err_envelope("AUTH_INVALID", "invalid or missing token", 401, None, meta)
        # 2 agent allow-list (inverse of the same table; counts guardrail tool_not_allowed)
        if f"{self.name}.{tool}" not in self.allowlists.get(agent, set()):
            return self._deny("tool_not_allowed", agent, meta, guard=("tool_not_allowed", None))
        # 3 role / service scope
        if caller.role == "service":
            if not spec.service_scope or spec.service_scope not in caller.scopes:
                metrics.add("sh.auth.failures", reason="forbidden_scope", service=self.name)
                return self._deny("forbidden_scope", agent, meta)
        elif caller.role not in spec.roles:
            metrics.add("sh.auth.failures", reason="forbidden_role", service=self.name)
            return self._deny("forbidden_role", agent, meta)
        # 4 patient scope (role patient: own id only)
        if spec.patient_arg and caller.role == "patient":
            r = check_tool_patient_scope("patient", caller.patient_id, {"patient_id": args.get(spec.patient_arg)},
                                         agent=agent)
            if r.blocked:
                metrics.add("sh.auth.failures", reason="forbidden_scope", service=self.name)
                return self._deny("forbidden_scope", agent, meta)
        # 5 confirmation
        if spec.confirm or tool in CONFIRM_TOOLS:
            r = require_confirmation(agent, tool, args.get("confirmed") if args.get("confirmed") is True else False)
            if r.blocked:
                return err_envelope("GUARDRAIL_BLOCKED", "explicit confirmation is required", 422,
                                    {"rule": "missing_confirmation", "stage": "tool"}, meta)
        # 6 validation
        try:
            valid = model(**{k: v for k, v in args.items()})
        except ValidationError as e:
            return err_envelope("VALIDATION_ERROR", "invalid arguments", 400,
                                {"fields": [".".join(str(x) for x in er["loc"]) for er in e.errors()]}, meta)
        kwargs = valid.model_dump()
        # 7 handler
        CALL_CTX.set({"agent": agent, "correlation_id": meta.get("correlation_id"), "tool": tool})
        try:
            res = handler(caller, **kwargs)
            if inspect.isawaitable(res):
                res = await res
        except AppError as e:
            return err_envelope(e.code, e.message, e.http_status, e.details if isinstance(e.details, dict) else None, meta)
        except Exception as e:  # tools never raise
            log.error("tool.failed", tool=tool, agent=agent, exc=e)
            return err_envelope("INTERNAL_ERROR", "tool failed", 500, None, meta)
        if isinstance(res, ToolOutput):
            meta["source"] = res.source
            res = res.data
        return ok_envelope(res, meta)

    def _deny(self, reason: str, agent: str, meta: dict, guard: tuple | None = None) -> dict:
        log.audit("tool.denied", tool=meta["tool"], agent=agent, status=reason)
        if reason == "forbidden_scope" and self.registry[meta["tool"]][0].patient_arg:
            metrics.add("sh.agent.guardrail_blocks", agent=agent, rule="scope_violation")
        if guard and guard[0] == "tool_not_allowed":
            metrics.add("sh.agent.guardrail_blocks", agent=agent, rule="tool_not_allowed")
        return err_envelope("AUTH_FORBIDDEN", "not allowed", 403, {"reason": reason}, meta)

    # ------------------------------------------------------------------ FastMCP / ASGI
    @property
    def mcp(self):
        if self._mcp is None:
            self._mcp = self._build_fastmcp()
        return self._mcp

    def _build_fastmcp(self):
        from mcp.server.fastmcp import Context, FastMCP
        mcp = FastMCP(self.name, stateless_http=True, streamable_http_path="/mcp")
        for tool, (spec, handler, model) in self.registry.items():
            mcp.add_tool(self._wrapper(tool, handler, Context), name=tool, description=spec.description or tool)
        return mcp

    def _wrapper(self, tool: str, handler: Handler, Context):
        params = [p for n, p in inspect.signature(handler).parameters.items() if n != "caller"]
        server = self

        async def wrapper(**kw):
            ctx = kw.pop("ctx", None)
            h = {}
            try:
                h = {k.lower(): v for k, v in ctx.request_context.request.headers.items()}
            except Exception:
                pass
            token = h.get("authorization", "")
            token = token[7:] if token.lower().startswith("bearer ") else token
            return await server.call(tool, kw, agent=h.get("x-agent-name", ""), token=token,
                                     correlation_id=h.get("x-correlation-id"))

        wrapper.__name__ = tool
        ctxp = inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=Context)
        kwonly = [p.replace(kind=inspect.Parameter.KEYWORD_ONLY) for p in params]
        wrapper.__signature__ = inspect.Signature(kwonly + [ctxp])  # type: ignore[attr-defined]
        wrapper.__annotations__ = {p.name: p.annotation for p in kwonly if p.annotation is not inspect._empty}
        wrapper.__annotations__["ctx"] = Context
        return wrapper

    @property
    def app(self):
        """FastAPI app: /health, /ready, MCP streamable HTTP at /mcp."""
        if self._app is None:
            from contextlib import asynccontextmanager

            from fastapi import FastAPI
            from fastapi.responses import Response
            mcp_app = self.mcp.streamable_http_app()

            @asynccontextmanager
            async def lifespan(_app):
                async with self.mcp.session_manager.run():
                    yield

            app = FastAPI(lifespan=lifespan, title=f"{self.name}-mcp")
            app.get("/health")(lambda: {"status": "ok"})
            app.get("/ready")(lambda: {"status": "ready", "checks": {"tools": len(self.registry)}})
            app.get("/metrics")(
                lambda: Response(
                    content=metrics.render_prometheus(f"{self.name}-mcp"),
                    media_type="text/plain; version=0.0.4; charset=utf-8",
                )
            )
            app.mount("/", mcp_app)
            self._app = app
        return self._app


def _args_model(tool: str, handler: Handler) -> type[BaseModel]:
    fields: dict[str, Any] = {}
    for n, p in inspect.signature(handler).parameters.items():
        if n == "caller":
            continue
        ann = Any if p.annotation is inspect._empty else p.annotation
        fields[n] = (ann, ... if p.default is inspect._empty else p.default)
    return create_model(f"{tool}_args", __config__=ConfigDict(extra="ignore"), **fields)


def _default_authenticate(token: str) -> Caller:
    from common import auth
    u = auth.decode_token(token)
    return Caller(sub=u.sub, role=u.role, patient_id=u.patient_id, doctor_id=u.doctor_id, scopes=list(u.scopes),
                  token=token)


def make_mcp_server(name: str, tools: list[tuple[ToolSpec, Handler]], *, allowlists: dict[str, Any] | None = None,
                    authenticate: Callable[[str], Caller] | None = None) -> McpServer:
    """`name` = server key of 06 2.3 (appointment, patient_lite, emr_read, lab, pharmacy, billing,
    operations_metrics). `tools` = [(ToolSpec, handler(caller, **args))]. allowlists default = guardrails.ALLOWLISTS."""
    return McpServer(name, tools, allowlists, authenticate)
