"""Orchestrator FastAPI app (:8300)."""
from __future__ import annotations

from agents.orchestrator.api import router
from agents.orchestrator.inbox import build_inbox_consumers
from agents.orchestrator.scheduler import OrchestratorScheduler
from agents.orchestrator.service import OrchestratorService
from common.app_factory import create_app


def build_app(*, engine=None, bus=None, rest=None, llm=None, agents=None, tools=None,
              start_background: bool = True, uses_bus: bool = True):
    state_box: dict = {}

    def _startup(_app):
        if start_background:
            for c in state_box.get("consumers", []):
                c.start()
            if state_box.get("scheduler"):
                state_box["scheduler"].start()

    def _shutdown(_app):
        if state_box.get("scheduler"):
            state_box["scheduler"].stop()
        for c in state_box.get("consumers", []):
            c.stop()

    app = create_app(
        "orchestrator",
        routers=[router],
        enable_relay=False,
        engine=engine,
        bus=bus,
        start_background=start_background,
        uses_bus=uses_bus,
        on_startup=[_startup],
        on_shutdown=[_shutdown],
    )
    svc = OrchestratorService(app.state.session_factory, rest=rest, llm=llm, agents=agents, tools=tools)
    app.state.orchestrator = svc
    consumers = build_inbox_consumers(svc) if uses_bus else []
    for c in consumers:
        c.bind(app.state.session_factory, app.state.bus, "orchestrator")
    app.state.consumers = consumers
    sched = OrchestratorScheduler(svc)
    app.state.scheduler = sched
    state_box["consumers"] = consumers
    state_box["scheduler"] = sched
    return app


app = build_app()
