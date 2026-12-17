"""Lab consumer (subscription 'lab-service': LabOrdered) and the critical-overdue scheduler (D20)."""
from __future__ import annotations

import threading
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from common import config, metrics
from common import logging as shlog
from common.db import session_scope, utcnow
from common.events.consumer import BaseConsumer
from common.events.outbox import add_event

from . import models as m
from .logic import (
    loads_tests,  # noqa: F401
    ts,
)

log = shlog.get_logger("lab.scheduler")


def _parse(v: str) -> datetime:
    return datetime.strptime(v.replace("Z", "")[:19], "%Y-%m-%dT%H:%M:%S")


def on_lab_ordered(s: Session, env: dict) -> None:
    d = env["data"]
    if s.get(m.LabOrder, d["order_id"]) is not None:
        return
    import json
    s.add(m.LabOrder(order_id=d["order_id"], patient_id=d["patient_id"], encounter_id=d["encounter_id"],
                     doctor_id=d.get("doctor_id"), tests_json=json.dumps(d["tests"]), priority=d["priority"],
                     status="ordered", ordered_at=_parse(env["occurred_at"])))


def make_consumer() -> BaseConsumer:
    return BaseConsumer("lab-service", {"LabOrdered": on_lab_ordered})


def mark_overdue(sf: sessionmaker, now: datetime | None = None) -> int:
    """Alerts still `sent` after CRITICAL_ACK_TARGET_MIN -> `late` + CriticalLabValueOverdue (once per alert)."""
    now = now or utcnow()
    target = config.get_int("CRITICAL_ACK_TARGET_MIN", 10)
    n = 0
    with session_scope(sf) as s:
        for a in s.scalars(select(m.CriticalAlert).where(m.CriticalAlert.status == "sent",
                                                         m.CriticalAlert.detected_at < now - timedelta(minutes=target))):
            a.status = "late"
            add_event(s, "CriticalLabValueOverdue", {
                "alert_id": a.alert_id, "order_id": a.order_id, "patient_id": a.patient_id,
                "doctor_id": a.doctor_id, "test_code": a.test_code, "detected_at": ts(a.detected_at),
                "overdue_after_min": target}, patient_id=a.patient_id)
            n += 1
    for _ in range(n):
        metrics.add("sh.lab.critical_alerts", 1, status="late")
    return n


def start_scheduler(app) -> None:
    interval = config.get_float("SCHEDULER_INTERVAL_SEC", 30)
    stop = threading.Event()
    app.state.scheduler_stop = stop

    def loop():
        while not stop.wait(interval):
            try:
                mark_overdue(app.state.session_factory)
            except Exception as e:  # pragma: no cover
                log.error("scheduler.error", error_code="INTERNAL_ERROR", exc=e)
    threading.Thread(target=loop, daemon=True, name="lab-scheduler").start()


def stop_scheduler(app) -> None:
    ev = getattr(app.state, "scheduler_stop", None)
    if ev:
        ev.set()
