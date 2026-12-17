"""BaseConsumer (idempotent, retry -> dead-letter + failed_work)."""
from __future__ import annotations

import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from common import config, metrics
from common import logging as shlog
from common.db import ProcessedEvent, add_failed_work, session_scope
from common.errors import AppError, EventSchemaError
from common.events.envelope import validate_envelope
from common.telemetry import continue_trace, start_span

Handler = Callable[[Session, dict], None]


class BaseConsumer:
    """BaseConsumer(subscription, handlers={'EventType': fn(session, envelope)}). Wire via create_app(consumers=[...])
    or call poll_once() in tests. `handlers` may be given at construction or by subclassing (override `handlers`)."""

    def __init__(self, subscription: str, handlers: dict[str, Handler] | None = None, *,
                 session_factory: sessionmaker | None = None, bus: Any = None, service_name: str | None = None,
                 max_delivery: int | None = None, poll_interval: float = 0.5, retry_delay: float = 0.0,
                 topic: str | None = None):
        self.subscription = subscription
        self.handlers = handlers or {}
        self.sf, self.bus = session_factory, bus
        self.service = service_name or subscription
        self.max_delivery = max_delivery or config.get_int("EVENT_MAX_DELIVERY", 5)
        self.poll_interval, self.retry_delay = poll_interval, retry_delay
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.topic = topic

    def bind(self, session_factory: sessionmaker, bus: Any, service_name: str | None = None) -> BaseConsumer:
        self.sf = self.sf or session_factory
        self.bus = self.bus or bus
        if service_name:
            self.service = service_name
        if self.topic and hasattr(self.bus, "subscribe"):
            self.bus.subscribe(self.topic, self.subscription, list(self.handlers) or None)
        return self

    # -- core
    def _dead(self, msg, code: str, reason: str, env: dict | None, event_type: str) -> None:
        with session_scope(self.sf) as s:
            add_failed_work(s, "event", (env or {}).get("event_id") or msg.message_id, code, reason,
                            json.dumps(env) if env else None, msg.delivery_count)
        metrics.add("sh.events.dead_lettered", 1, event_type=event_type, service=self.service)
        shlog.get_logger("consumer").error("event.dead_lettered", event_type=event_type,
                                           event_id=(env or {}).get("event_id"), subscription=self.subscription,
                                           delivery_count=msg.delivery_count, error_code=code, status="dead_lettered")
        self.bus.dead_letter(msg, code, reason)

    def process(self, msg) -> str:
        """Returns 'done' | 'duplicate' | 'ignored' | 'retry' | 'dead'."""
        env = msg.envelope
        try:
            validate_envelope(env)
        except EventSchemaError as e:
            self._dead(msg, "EVENT_SCHEMA_INVALID", e.message, None, "unknown")
            return "dead"
        et = env["event_type"]
        handler = self.handlers.get(et)
        if handler is None:
            self.bus.complete(msg)
            return "ignored"
        with shlog.bind(operation=f"consume {et}", correlation_id=env["correlation_id"]), \
                continue_trace(env["traceparent"]), start_span("event.consume", {"event_type": et}):
            try:
                with session_scope(self.sf) as s:
                    if s.get(ProcessedEvent, (env["event_id"], self.subscription)) is not None:
                        dup = True
                    else:
                        dup = False
                        handler(s, env)
                        s.add(ProcessedEvent(event_id=env["event_id"], consumer=self.subscription))
                if dup:
                    metrics.add("sh.events.duplicates", 1, event_type=et, service=self.service)
                    self.bus.complete(msg)
                    return "duplicate"
                metrics.add("sh.events.consumed", 1, event_type=et, service=self.service)
                try:
                    t = datetime.strptime(env["occurred_at"].replace("Z", "")[:26], "%Y-%m-%dT%H:%M:%S.%f") \
                        if "." in env["occurred_at"] else datetime.strptime(env["occurred_at"][:19], "%Y-%m-%dT%H:%M:%S")
                    metrics.observe("sh.events.latency_ms",
                                    max(0.0, (datetime.now(UTC).replace(tzinfo=None) - t).total_seconds() * 1000),
                                    event_type=et)
                except Exception:
                    pass
                self.bus.complete(msg)
                return "done"
            except EventSchemaError as e:
                self._dead(msg, "EVENT_SCHEMA_INVALID", e.message, env, et)
                return "dead"
            except Exception as e:
                code = e.code if isinstance(e, AppError) else "INTERNAL_ERROR"
                shlog.get_logger("consumer").warning("event.handler_failed", event_type=et, event_id=env["event_id"],
                                                     subscription=self.subscription, delivery_count=msg.delivery_count,
                                                     error_code=code, exc=e)
                if msg.delivery_count >= self.max_delivery:
                    self._dead(msg, "EVENT_DEAD_LETTER", f"{type(e).__name__}", env, et)
                    return "dead"
                self.bus.abandon(msg, self.retry_delay)
                return "retry"

    def poll_once(self, max_messages: int = 10) -> int:
        n = 0
        for msg in self.bus.receive(self.subscription, max_messages):
            self.process(msg)
            n += 1
        return n

    def redrive(self, session: Session, envelope: dict) -> None:
        """Re-run the handler for a stored envelope inside the caller's session (idempotent)."""
        validate_envelope(envelope)
        h = self.handlers.get(envelope["event_type"])
        if h is None:
            raise EventSchemaError("no handler")
        if session.get(ProcessedEvent, (envelope["event_id"], self.subscription)) is None:
            h(session, envelope)
            session.add(ProcessedEvent(event_id=envelope["event_id"], consumer=self.subscription))

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                n = self.poll_once()
            except Exception as e:
                shlog.get_logger("consumer").error("consumer.loop_error", subscription=self.subscription, exc=e)
                n = 0
            if n == 0:
                self._stop.wait(self.poll_interval)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name=f"consumer-{self.subscription}")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)


Consumer = BaseConsumer
