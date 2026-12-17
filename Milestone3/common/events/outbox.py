"""Transactional outbox + relay (D24)."""
from __future__ import annotations

import json
import threading
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from common import config, metrics
from common import logging as shlog
from common.db import Outbox, add_failed_work, session_scope, utcnow
from common.events.envelope import build_envelope, validate_envelope
from common.events.topology import topic_for
from common.pseudonym import patient_ref as make_patient_ref

_nudge = threading.Event()


def nudge() -> None:
    _nudge.set()


def add_event(session: Session, event_type: str, data: dict, patient_ref: str | None = None, *,
              patient_id: str | None = None, correlation_id: str | None = None, producer: str | None = None,
              event_version: int = 1, occurred_at: str | None = None) -> dict:
    """Write an outbox row in the CALLER's transaction (caller commits). patient_id= computes patient_ref.
    Returns the envelope."""
    if patient_ref is None and patient_id:
        patient_ref = make_patient_ref(patient_id)
    env = build_envelope(event_type, data, producer=producer, patient_ref=patient_ref,
                         correlation_id=correlation_id, event_version=event_version, occurred_at=occurred_at)
    validate_envelope(env)
    session.add(Outbox(event_id=env["event_id"], event_type=event_type, topic=topic_for(event_type),
                       payload_json=json.dumps(env, separators=(",", ":"), default=str)))
    nudge()
    return env


class OutboxRelay:
    def __init__(self, session_factory: sessionmaker, bus: Any, service_name: str | None = None,
                 poll_ms: int | None = None, batch: int | None = None, max_attempts: int = 10):
        self.sf, self.bus = session_factory, bus
        self.service = service_name or config.service_name()
        self.poll = (poll_ms if poll_ms is not None else config.get_int("OUTBOX_POLL_MS", 500)) / 1000.0
        self.batch = batch or config.get_int("OUTBOX_BATCH", 50)
        self.max_attempts = max_attempts
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def run_once(self) -> int:
        """Publish pending rows (oldest first). Returns number published."""
        n = 0
        with session_scope(self.sf) as s:
            rows = s.scalars(select(Outbox).where(Outbox.sent_at.is_(None), Outbox.attempts < self.max_attempts)
                             .order_by(Outbox.id).limit(self.batch)).all()
            for r in rows:
                try:
                    env = json.loads(r.payload_json)
                    validate_envelope(env)
                    self.bus.publish(r.topic, env)
                    r.sent_at = utcnow()
                    n += 1
                    metrics.add("sh.events.published", 1, event_type=r.event_type, service=self.service)
                except Exception as e:
                    r.attempts += 1
                    r.last_error = f"{type(e).__name__}"[:200]
                    shlog.get_logger("outbox").warning("outbox.publish_failed", event_type=r.event_type,
                                                       event_id=r.event_id, attempt=r.attempts,
                                                       error_code="EVENT_PUBLISH_FAILED")
                    if r.attempts >= self.max_attempts:
                        add_failed_work(s, "event", r.event_id, "EVENT_PUBLISH_FAILED", r.last_error,
                                        r.payload_json, r.attempts)
        return n

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception as e:
                shlog.get_logger("outbox").error("outbox.loop_error", error_code="DB_ERROR", exc=e)
            _nudge.wait(self.poll)
            _nudge.clear()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name=f"relay-{self.service}")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        _nudge.set()
        if self._thread:
            self._thread.join(timeout=3)
