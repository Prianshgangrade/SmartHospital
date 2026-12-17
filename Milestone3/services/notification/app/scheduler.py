"""In-process scheduler loop (D17): every SCHEDULER_INTERVAL_SEC run service.run_due."""
from __future__ import annotations

import threading

from common import config
from common import logging as shlog
from services.notification.app import service

_state: dict = {"thread": None, "stop": threading.Event()}


def _loop(sf) -> None:
    interval = config.get_float("SCHEDULER_INTERVAL_SEC", 30)
    while not _state["stop"].is_set():
        try:
            service.run_due(sf)
        except Exception as e:
            shlog.get_logger("scheduler").error("scheduler.error", error_code="INTERNAL_ERROR", exc=e)
        _state["stop"].wait(interval)


def start(app) -> None:
    from services.notification.app.seed import seed_templates
    seed_templates(app.state.session_factory)
    stop = threading.Event()
    _state["stop"] = stop
    t = threading.Thread(target=_loop, args=(app.state.session_factory,), daemon=True, name="notify-scheduler")
    _state["thread"] = t
    t.start()


def stop(app) -> None:
    _state["stop"].set()
    if _state["thread"]:
        _state["thread"].join(timeout=3)
