"""appointment-service entrypoint: python -m uvicorn services.appointment.app.main:app --port 8104"""
from __future__ import annotations

from common import config
from common.app_factory import create_app
from services.appointment.app.api import router
from services.appointment.app.scheduler import Scheduler

SERVICE_NAME = "appointment-service"


def _start_scheduler(app) -> None:
    if config.get_bool("SCHEDULER_ENABLED", True):
        app.state.scheduler = Scheduler(app.state.session_factory)
        app.state.scheduler.start()


def _stop_scheduler(app) -> None:
    sch = getattr(app.state, "scheduler", None)
    if sch:
        sch.stop()


app = create_app(SERVICE_NAME, [router], on_startup=[_start_scheduler], on_shutdown=[_stop_scheduler])
