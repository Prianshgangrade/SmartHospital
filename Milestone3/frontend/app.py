"""Basic web frontend UI and same-origin API reverse proxy (:8080)."""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from common import config, metrics
from common import logging as shlog

STATIC_DIR = Path(__file__).resolve().parent / "static"

SERVICE_DEFAULTS: dict[str, tuple[str, str]] = {
    "identity": ("IDENTITY_URL", "http://localhost:8101"),
    "patient": ("PATIENT_URL", "http://localhost:8102"),
    "doctor-staff": ("DOCTOR_STAFF_URL", "http://localhost:8103"),
    "appointment": ("APPOINTMENT_URL", "http://localhost:8104"),
    "emr": ("EMR_URL", "http://localhost:8105"),
    "lab": ("LAB_URL", "http://localhost:8106"),
    "pharmacy": ("PHARMACY_URL", "http://localhost:8107"),
    "billing": ("BILLING_URL", "http://localhost:8108"),
    "bed-ward": ("BED_WARD_URL", "http://localhost:8109"),
    "notification": ("NOTIFICATION_URL", "http://localhost:8110"),
    "orchestrator": ("ORCHESTRATOR_URL", "http://localhost:8300"),
}

FORWARD_HEADERS = (
    "authorization",
    "content-type",
    "idempotency-key",
    "x-correlation-id",
    "x-purpose",
)


def backend_urls() -> dict[str, str]:
    out: dict[str, str] = {}
    for key, (env_name, default) in SERVICE_DEFAULTS.items():
        val = (os.environ.get(env_name) or config.get(env_name) or default).rstrip("/")
        out[key] = val
    return out


def build_app(transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    config.set_service_name("frontend")
    shlog.setup_logging("frontend")

    app = FastAPI(title="Smart Hospital Web Portal", version="1.0.0")
    app.state.transport = transport

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "frontend"}

    @app.get("/ready")
    def ready() -> dict[str, Any]:
        return {"status": "ready", "checks": {"static_assets": "ok" if STATIC_DIR.exists() else "fail"}}

    @app.get("/metrics")
    def prom_metrics() -> Response:
        return Response(
            content=metrics.render_prometheus("frontend"),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    @app.get("/api/services")
    def list_services() -> dict[str, list[str]]:
        return {"services": sorted(SERVICE_DEFAULTS)}

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.api_route(
        "/api/{service}/{path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    )
    async def proxy(service: str, path: str, request: Request) -> Response:
        targets = backend_urls()
        base = targets.get(service)
        if not base:
            return JSONResponse(
                {"error": {"code": "NOT_FOUND", "message": f"unknown backend '{service}'"}},
                status_code=404,
            )

        clean_path = path.lstrip("/")
        url = f"{base}/{clean_path}"
        if request.url.query:
            url = f"{url}?{request.url.query}"

        headers: dict[str, str] = {}
        for h in FORWARD_HEADERS:
            val = request.headers.get(h)
            if val:
                headers[h] = val
        gw_key = config.get("GATEWAY_SHARED_KEY")
        if gw_key:
            headers["X-Gateway-Key"] = gw_key

        body = await request.body()
        kw: dict[str, Any] = {"timeout": 30.0}
        if app.state.transport is not None:
            kw["transport"] = app.state.transport

        try:
            t0 = time.perf_counter()
            async with httpx.AsyncClient(**kw) as client:
                upstream = await client.request(
                    request.method,
                    url,
                    headers=headers,
                    content=body if body else None,
                )
            metrics.record_http_request(
                request.method,
                upstream.status_code,
                (time.perf_counter() - t0) * 1000.0,
                service="frontend",
            )
        except httpx.HTTPError as exc:
            metrics.record_http_request(request.method, 503, 0.0, service="frontend")
            return JSONResponse(
                {
                    "error": {
                        "code": "DEP_UNAVAILABLE",
                        "message": f"upstream {service} unreachable: {exc}",
                    }
                },
                status_code=503,
            )

        resp_headers = {}
        for h in ("content-type", "x-correlation-id", "idempotent-replay"):
            v = upstream.headers.get(h)
            if v:
                resp_headers[h] = v
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            headers=resp_headers,
        )

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    return app


app = build_app()
