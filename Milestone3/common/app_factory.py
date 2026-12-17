"""create_app(service_name, routers=[], consumers=[], ...) -> FastAPI with health, error handlers, middleware, relay, consumers."""
from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response
from sqlalchemy import func, select, text

from common import config, metrics
from common import logging as shlog
from common.admin_routes import router as admin_router
from common.db import Outbox, create_all, make_engine, make_session_factory, utcnow
from common.events.bus import get_bus
from common.events.consumer import BaseConsumer
from common.events.outbox import OutboxRelay
from common.middleware import install_middleware
from common.telemetry import setup_telemetry


def create_app(service_name: str, routers: list | None = None, consumers: list[BaseConsumer] | None = None,
               enable_relay: bool = True, ready_checks: list[Callable[[], bool]] | dict[str, Callable[[], bool]] | None = None,
               *, engine: Any = None, bus: Any = None, title: str | None = None, create_tables: bool = True,
               start_background: bool = True, uses_bus: bool = True, include_admin_routes: bool = True,
               on_startup: list[Callable[[FastAPI], None]] | None = None,
               on_shutdown: list[Callable[[FastAPI], None]] | None = None) -> FastAPI:
    config.set_service_name(service_name)
    shlog.setup_logging(service_name)
    setup_telemetry(service_name)
    engine = engine or make_engine(service_name)
    sf = make_session_factory(engine)
    bus = bus if bus is not None else (get_bus() if uses_bus else None)
    consumers = consumers or []
    relay = OutboxRelay(sf, bus, service_name) if (enable_relay and bus is not None) else None
    for c in consumers:
        c.bind(sf, bus, service_name)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        if create_tables:
            create_all(engine)
        for h in on_startup or []:
            h(app)
        if start_background:
            if relay:
                relay.start()
            for c in consumers:
                c.start()
        shlog.get_logger("app").info("service.started", status="started")
        try:
            yield
        finally:
            for c in consumers:
                c.stop()
            if relay:
                relay.stop()
            for h in on_shutdown or []:
                h(app)

    app = FastAPI(title=title or service_name, version="1.0.0", lifespan=lifespan)
    app.state.service_name = service_name
    app.state.engine, app.state.session_factory, app.state.bus = engine, sf, bus
    app.state.relay, app.state.consumers = relay, consumers
    if create_tables:
        create_all(engine)
    install_middleware(app)

    checks: dict[str, Callable[[], bool]] = {}
    if isinstance(ready_checks, dict):
        checks.update(ready_checks)
    for i, fn in enumerate(ready_checks or [] if not isinstance(ready_checks, dict) else []):
        checks[getattr(fn, "__name__", f"check{i}")] = fn

    def _db() -> bool:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
        return True

    @app.get("/health", tags=["platform"])
    def health():
        return {"status": "ok", "service": service_name}

    @app.get("/metrics", tags=["platform"])
    def prom_metrics():
        return Response(content=metrics.render_prometheus(service_name), media_type="text/plain; version=0.0.4; charset=utf-8")

    @app.get("/ready", tags=["platform"])
    def ready():
        res: dict[str, str] = {}
        allc: dict[str, Callable[[], bool]] = {"database": _db}
        if bus is not None:
            allc["service_bus"] = bus.ping
        allc.update(checks)
        for k, fn in allc.items():
            try:
                res[k] = "ok" if fn() else "fail"
            except Exception:
                res[k] = "fail"
        ok = all(v == "ok" for v in res.values())
        return JSONResponse({"status": "ready" if ok else "not_ready", "checks": res}, status_code=200 if ok else 503)

    for r in routers or []:
        app.include_router(r)
    if include_admin_routes:
        app.include_router(admin_router)
    if enable_relay and bus is not None:
        def _outbox_pending():
            try:
                with sf() as s:
                    cnt = s.scalar(select(func.count()).select_from(Outbox).where(Outbox.sent_at.is_(None))) or 0
                return [(float(cnt), {})]
            except Exception:  # noqa: BLE001
                return []

        def _outbox_oldest_age():
            try:
                with sf() as s:
                    oldest = s.scalar(select(func.min(Outbox.created_at)).where(Outbox.sent_at.is_(None)))
                age = max(0.0, (utcnow() - oldest).total_seconds()) if oldest is not None else 0.0
                return [(age, {})]
            except Exception:  # noqa: BLE001
                return []

        metrics.register_gauge("sh.outbox.pending", _outbox_pending, replace=True)
        metrics.register_gauge("sh.outbox.oldest_age_s", _outbox_oldest_age, replace=True)
    return app
