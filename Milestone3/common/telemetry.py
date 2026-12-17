"""OpenTelemetry helpers. Exporter only when APPLICATIONINSIGHTS_CONNECTION_STRING is set (and ENV_NAME != test)."""
from __future__ import annotations

import contextlib
import functools
import inspect
import os
import re
from collections.abc import Callable, Iterator
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.trace import SpanKind
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from common import config
from common import logging as shlog
from common.logging import FORBIDDEN_KEYS, is_forbidden

_setup_done = False
_prop = TraceContextTextMapPropagator()
_TP_RE = re.compile(r"^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$")

__all__ = ["setup_telemetry", "get_tracer", "start_span", "traced", "inject_headers", "current_traceparent",
           "current_trace_id", "continue_trace", "set_span_attrs", "record_error", "shutdown_telemetry",
           "FORBIDDEN_KEYS", "SpanKind"]


def setup_telemetry(service_name: str) -> None:
    global _setup_done
    if _setup_done:
        return
    _setup_done = True
    os.environ.setdefault("OTEL_SERVICE_NAME", service_name)
    cs = config.get("APPLICATIONINSIGHTS_CONNECTION_STRING")
    if not cs or config.env_name() == "test":
        return
    try:
        from azure.monitor.opentelemetry import configure_azure_monitor
        configure_azure_monitor(connection_string=cs)
    except Exception as e:  # never break startup on telemetry
        shlog.get_logger("telemetry").warning("telemetry.setup_failed", status="skipped", exc=e)


def get_tracer() -> trace.Tracer:
    return trace.get_tracer("smarthospital")


def set_span_attrs(**attrs: Any) -> None:
    span = trace.get_current_span()
    for k, v in attrs.items():
        if v is not None and not is_forbidden(k):
            span.set_attribute(k.replace("__", "."), v)


def current_traceparent() -> str | None:
    carrier: dict[str, str] = {}
    _prop.inject(carrier)
    return carrier.get("traceparent")


def current_trace_id() -> str:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx and ctx.is_valid else "0" * 32


@contextlib.contextmanager
def continue_trace(traceparent: str | None) -> Iterator[None]:
    if not traceparent or not _TP_RE.match(traceparent):
        yield
        return
    ctx = _prop.extract({"traceparent": traceparent})
    token = otel_context.attach(ctx)
    try:
        yield
    finally:
        otel_context.detach(token)


@contextlib.contextmanager
def start_span(name: str, attributes: dict[str, Any] | None = None, kind: SpanKind = SpanKind.INTERNAL,
               start_time: int | None = None, parent_traceparent: str | None = None) -> Iterator[Any]:
    attrs = {k: v for k, v in (attributes or {}).items() if v is not None and not is_forbidden(k)}
    with continue_trace(parent_traceparent):
        with get_tracer().start_as_current_span(name, kind=kind, attributes=attrs, start_time=start_time) as span:
            yield span


def traced(name: str, attrs: Callable[..., dict] | None = None) -> Callable:
    def deco(fn: Callable) -> Callable:
        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def aw(*a: Any, **k: Any) -> Any:
                with start_span(name, attrs(*a, **k) if attrs else None):
                    return await fn(*a, **k)
            return aw

        @functools.wraps(fn)
        def w(*a: Any, **k: Any) -> Any:
            with start_span(name, attrs(*a, **k) if attrs else None):
                return fn(*a, **k)
        return w
    return deco


def inject_headers(headers: dict[str, str]) -> dict[str, str]:
    tp = current_traceparent()
    if tp:
        headers["traceparent"] = tp
    headers["X-Correlation-Id"] = shlog.get_correlation_id()
    return headers


def record_error(exc: BaseException, code: str | None = None) -> None:
    span = trace.get_current_span()
    try:
        span.record_exception(exc)
        span.set_status(trace.Status(trace.StatusCode.ERROR))
        if code:
            span.set_attribute("error.code", code)
    except Exception:
        pass


def shutdown_telemetry() -> None:
    try:
        trace.get_tracer_provider().shutdown()  # type: ignore[attr-defined]
    except Exception:
        pass
