"""Correlation id, optional gateway key, access log. Pure ASGI-ish via BaseHTTPMiddleware."""
from __future__ import annotations

import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from common import auth, errors, metrics
from common import logging as shlog


def operation_name(request: Request) -> str:
    route = request.scope.get("route")
    return f"{request.method} {getattr(route, 'path', request.url.path)}"


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        shlog.set_correlation_id(request.headers.get("x-correlation-id"))
        cid = shlog.get_correlation_id()
        shlog.user_role_var.set(None)
        shlog.patient_ref_var.set(None)
        key = auth.gateway_key_expected()
        if key and not any(request.url.path.startswith(p) for p in auth.GATEWAY_EXEMPT):
            if request.headers.get("x-gateway-key") != key:
                metrics.record_auth_failure("missing_gateway_key")
                resp = JSONResponse(errors.body("AUTH_INVALID", "invalid gateway key", None, cid), status_code=401)
                resp.headers["X-Correlation-Id"] = cid
                return resp
        t0 = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Correlation-Id"] = cid
            return response
        finally:
            path = request.url.path
            dur_ms = int((time.perf_counter() - t0) * 1000)
            if path not in ("/health", "/ready", "/metrics"):
                metrics.record_http_request(request.method, status, dur_ms)
                shlog.get_logger("http").info(
                    "http.request", operation=operation_name(request), status=status,
                    duration_ms=dur_ms, user_role=shlog.user_role_var.get())



def install_middleware(app: FastAPI) -> None:
    app.add_middleware(CorrelationIdMiddleware)
    errors.install_error_handlers(app)
