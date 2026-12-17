"""Event bus: InMemoryBus (tests), LocalBus (shared SQLite broker, multi-process), ServiceBusBus (azure, lazy).

Interface (all buses):
  publish(topic, envelope)                       fan-out to every subscription of the topic whose types match
  subscribe(topic, subscription, event_types=None)
  receive(subscription, max_messages=10, lock_seconds=30) -> list[BusMessage]
  complete(msg) / abandon(msg, delay=0.0) / dead_letter(msg, reason, description=None)
  dead_letters(subscription) -> list[dict]; pending_count(subscription) -> int; ping() -> bool
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from common import config
from common.events.topology import SUBSCRIPTIONS, TOPICS


@dataclass
class BusMessage:
    topic: str
    subscription: str
    body: str                      # raw JSON text
    delivery_count: int = 1
    message_id: str | None = None  # event_id
    subject: str | None = None     # event_type
    token: Any = None              # internal handle
    envelope: dict | None = None   # parsed body; None when the body is not a JSON object
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.envelope is None:
            try:
                v = json.loads(self.body)
                self.envelope = v if isinstance(v, dict) else None
            except Exception:
                self.envelope = None


class EventBus(Protocol):
    def publish(self, topic: str, envelope: dict) -> None: ...
    def subscribe(self, topic: str, subscription: str, event_types: list[str] | None = None) -> None: ...
    def receive(self, subscription: str, max_messages: int = 10, lock_seconds: float = 30) -> list[BusMessage]: ...
    def complete(self, msg: BusMessage) -> None: ...
    def abandon(self, msg: BusMessage, delay: float = 0.0) -> None: ...
    def dead_letter(self, msg: BusMessage, reason: str, description: str | None = None) -> None: ...


_SCHEMA = """
CREATE TABLE IF NOT EXISTS subs(topic TEXT, subscription TEXT, event_types TEXT, PRIMARY KEY(topic, subscription));
CREATE TABLE IF NOT EXISTS deliveries(
  id INTEGER PRIMARY KEY AUTOINCREMENT, topic TEXT, subscription TEXT, message_id TEXT, subject TEXT, body TEXT,
  status TEXT DEFAULT 'pending', delivery_count INTEGER DEFAULT 0, available_at REAL DEFAULT 0,
  locked_until REAL DEFAULT 0, dead_reason TEXT, dead_desc TEXT, enqueued_at REAL,
  UNIQUE(topic, subscription, message_id));
CREATE INDEX IF NOT EXISTS ix_deliv ON deliveries(subscription, status, available_at);
"""


class LocalBus:
    """SQLite broker. path=':memory:' gives a private in-process bus (InMemoryBus)."""

    def __init__(self, path: str | Path | None = None, seed_topology: bool = True):
        if path is None:
            path = config.work_dir("bus.db")
        self.path = str(path)
        self._mem = self.path == ":memory:"
        self._lock = threading.RLock()
        self._shared = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None) if self._mem else None
        c = self._conn()
        try:
            c.executescript(_SCHEMA)
            if seed_topology:
                for t, s, evs in SUBSCRIPTIONS:
                    c.execute("INSERT OR IGNORE INTO subs VALUES(?,?,?)", (t, s, json.dumps(evs or TOPICS[t])))
        finally:
            self._release(c)

    def _conn(self) -> sqlite3.Connection:
        if self._mem:
            self._lock.acquire()
            return self._shared  # type: ignore[return-value]
        c = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        try:
            c.execute("PRAGMA journal_mode=WAL")
        except Exception:
            pass
        return c

    def _release(self, c: sqlite3.Connection) -> None:
        if self._mem:
            self._lock.release()
        else:
            c.close()

    # -- api
    def subscribe(self, topic: str, subscription: str, event_types: list[str] | None = None) -> None:
        c = self._conn()
        try:
            c.execute("INSERT OR REPLACE INTO subs VALUES(?,?,?)",
                      (topic, subscription, json.dumps(event_types or TOPICS.get(topic, []) or ["*"])))
        finally:
            self._release(c)

    def publish(self, topic: str, envelope: dict) -> None:
        body = json.dumps(envelope, separators=(",", ":"), default=str)
        self._publish_raw(topic, body, envelope.get("event_id") if isinstance(envelope, dict) else None,
                          envelope.get("event_type") if isinstance(envelope, dict) else None)

    def publish_raw(self, topic: str, body: str, message_id: str | None = None, subject: str | None = None) -> None:
        """Test helper: publish arbitrary (possibly malformed) text to every subscription of the topic."""
        self._publish_raw(topic, body, message_id, subject, any_type=True)

    def _publish_raw(self, topic, body, message_id, subject, any_type=False) -> None:
        mid = message_id or f"raw-{time.time_ns()}"
        c = self._conn()
        try:
            for (sub, types) in c.execute("SELECT subscription, event_types FROM subs WHERE topic=?", (topic,)).fetchall():
                tl = json.loads(types)
                if not any_type and "*" not in tl and subject not in tl:
                    continue
                c.execute("INSERT OR IGNORE INTO deliveries(topic,subscription,message_id,subject,body,enqueued_at) "
                          "VALUES(?,?,?,?,?,?)", (topic, sub, mid, subject, body, time.time()))
        finally:
            self._release(c)

    def receive(self, subscription: str, max_messages: int = 10, lock_seconds: float = 30) -> list[BusMessage]:
        now = time.time()
        c = self._conn()
        out: list[BusMessage] = []
        try:
            c.execute("BEGIN IMMEDIATE")
            rows = c.execute(
                "SELECT id,topic,message_id,subject,body,delivery_count FROM deliveries WHERE subscription=? AND "
                "status='pending' AND available_at<=? AND locked_until<=? ORDER BY id LIMIT ?",
                (subscription, now, now, max_messages)).fetchall()
            for (id_, topic, mid, subj, body, dc) in rows:
                c.execute("UPDATE deliveries SET delivery_count=delivery_count+1, locked_until=? WHERE id=?",
                          (now + lock_seconds, id_))
                out.append(BusMessage(topic, subscription, body, dc + 1, mid, subj, token=id_))
            c.execute("COMMIT")
        except Exception:
            try:
                c.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            self._release(c)
        return out

    def _update(self, sql: str, args: tuple) -> None:
        c = self._conn()
        try:
            c.execute(sql, args)
        finally:
            self._release(c)

    def complete(self, msg: BusMessage) -> None:
        self._update("UPDATE deliveries SET status='done', locked_until=0 WHERE id=?", (msg.token,))

    def abandon(self, msg: BusMessage, delay: float = 0.0) -> None:
        self._update("UPDATE deliveries SET locked_until=0, available_at=? WHERE id=?", (time.time() + delay, msg.token))

    def dead_letter(self, msg: BusMessage, reason: str, description: str | None = None) -> None:
        self._update("UPDATE deliveries SET status='dead', locked_until=0, dead_reason=?, dead_desc=? WHERE id=?",
                     (reason, description, msg.token))

    def dead_letters(self, subscription: str) -> list[dict]:
        c = self._conn()
        try:
            rows = c.execute("SELECT message_id,subject,body,dead_reason,dead_desc,delivery_count FROM deliveries "
                             "WHERE subscription=? AND status='dead' ORDER BY id", (subscription,)).fetchall()
        finally:
            self._release(c)
        return [dict(message_id=r[0], subject=r[1], body=r[2], reason=r[3], description=r[4], delivery_count=r[5])
                for r in rows]

    def pending_count(self, subscription: str) -> int:
        c = self._conn()
        try:
            return c.execute("SELECT COUNT(*) FROM deliveries WHERE subscription=? AND status='pending'",
                             (subscription,)).fetchone()[0]
        finally:
            self._release(c)

    def ping(self) -> bool:
        c = self._conn()
        try:
            c.execute("SELECT 1")
            return True
        finally:
            self._release(c)


class InMemoryBus(LocalBus):
    """Private in-process bus for unit tests (same semantics as LocalBus)."""

    def __init__(self, seed_topology: bool = True):
        super().__init__(":memory:", seed_topology=seed_topology)


class ServiceBusBus:
    """Azure Service Bus adapter supporting connection-string or Managed Identity auth."""

    def __init__(
        self,
        namespace: str | None = None,
        connection_string: str | None = None,
        *,
        client: Any = None,
        admin_client: Any = None,
    ):
        self.namespace = namespace or config.get("SERVICEBUS_NAMESPACE")
        self._cs = connection_string or config.get("SERVICEBUS_CONNECTION_STRING")
        self._lock = threading.RLock()
        if client is not None:
            self.client = client
        else:
            from azure.servicebus import ServiceBusClient
            if self._cs:
                self.client = ServiceBusClient.from_connection_string(self._cs)
            else:
                from azure.identity import DefaultAzureCredential
                if not self.namespace:
                    raise ValueError("SERVICEBUS_CONNECTION_STRING or SERVICEBUS_NAMESPACE is required")
                self.client = ServiceBusClient(self.namespace, DefaultAzureCredential())
        self._admin_client = admin_client
        self._senders: dict[str, Any] = {}
        self._receivers: dict[str, Any] = {}
        self._sub_topic = {s: t for t, s, _ in SUBSCRIPTIONS}

    def _admin(self) -> Any:
        with self._lock:
            if self._admin_client is None:
                from azure.servicebus.management import ServiceBusAdministrationClient
                if self._cs:
                    self._admin_client = ServiceBusAdministrationClient.from_connection_string(self._cs)
                else:
                    from azure.identity import DefaultAzureCredential
                    self._admin_client = ServiceBusAdministrationClient(self.namespace, DefaultAzureCredential())
            return self._admin_client

    def _sender(self, topic: str) -> Any:
        with self._lock:
            if topic not in self._senders:
                self._senders[topic] = self.client.get_topic_sender(topic)
            return self._senders[topic]

    def publish(self, topic: str, envelope: dict) -> None:
        from azure.servicebus import ServiceBusMessage
        m = ServiceBusMessage(
            json.dumps(envelope, separators=(",", ":")),
            content_type="application/json",
            message_id=envelope["event_id"],
            subject=envelope["event_type"],
            correlation_id=envelope["correlation_id"],
            application_properties={
                "event_type": envelope["event_type"],
                "event_version": envelope["event_version"],
                "producer": envelope["producer"],
            },
        )
        self._sender(topic).send_messages(m)

    def subscribe(self, topic: str, subscription: str, event_types: list[str] | None = None) -> None:
        with self._lock:
            self._sub_topic[subscription] = topic

    def _topic_for(self, subscription: str) -> str:
        topic = self._sub_topic.get(subscription)
        if not topic:
            raise KeyError(f"unknown subscription {subscription}")
        return topic

    def _rx(self, subscription: str) -> Any:
        with self._lock:
            if subscription not in self._receivers:
                self._receivers[subscription] = self.client.get_subscription_receiver(
                    self._topic_for(subscription), subscription
                )
            return self._receivers[subscription]

    def receive(self, subscription: str, max_messages: int = 10, lock_seconds: float = 30) -> list[BusMessage]:
        msgs = self._rx(subscription).receive_messages(max_message_count=max_messages, max_wait_time=2)
        topic = self._topic_for(subscription)
        out: list[BusMessage] = []
        for m in msgs:
            raw = m.body
            body = raw.decode() if isinstance(raw, (bytes, bytearray)) else b"".join(raw).decode()
            out.append(
                BusMessage(
                    topic,
                    subscription,
                    body,
                    m.delivery_count or 1,
                    m.message_id,
                    m.subject,
                    token=m,
                )
            )
        return out

    def complete(self, msg: BusMessage) -> None:
        self._rx(msg.subscription).complete_message(msg.token)

    def abandon(self, msg: BusMessage, delay: float = 0.0) -> None:
        self._rx(msg.subscription).abandon_message(msg.token)

    def dead_letter(self, msg: BusMessage, reason: str, description: str | None = None) -> None:
        self._rx(msg.subscription).dead_letter_message(
            msg.token, reason=reason, error_description=description
        )

    def dead_letters(self, subscription: str, limit: int = 50) -> list[dict]:
        from azure.servicebus import ServiceBusSubQueue
        topic = self._topic_for(subscription)
        with self.client.get_subscription_receiver(topic, subscription, sub_queue=ServiceBusSubQueue.DEAD_LETTER) as rx:
            msgs = rx.peek_messages(max_message_count=limit)
        out: list[dict] = []
        for m in msgs:
            raw = m.body
            body = raw.decode() if isinstance(raw, (bytes, bytearray)) else b"".join(raw).decode()
            out.append(
                {
                    "message_id": m.message_id,
                    "subject": m.subject,
                    "body": body,
                    "reason": getattr(m, "dead_letter_reason", None),
                    "description": getattr(m, "dead_letter_error_description", None),
                    "delivery_count": m.delivery_count or 0,
                }
            )
        return out

    def pending_count(self, subscription: str) -> int:
        try:
            props = self._admin().get_subscription_runtime_properties(
                self._topic_for(subscription), subscription
            )
            return int(getattr(props, "active_message_count", 0) or 0)
        except Exception:  # noqa: S110
            return 0

    def ping(self) -> bool:
        try:
            self._admin().get_namespace_properties()
            return True
        except Exception:
            return self.client is not None

    def close(self) -> None:
        with self._lock:
            for r in self._receivers.values():
                try:
                    r.close()
                except Exception:  # noqa: S110
                    pass
            for s in self._senders.values():
                try:
                    s.close()
                except Exception:  # noqa: S110
                    pass
            self._receivers.clear()
            self._senders.clear()
            try:
                self.client.close()
            except Exception:  # noqa: S110
                pass


_default: dict[str, Any] = {}


def get_bus(kind: str | None = None) -> Any:
    """EVENT_BUS=local (default) -> shared LocalBus (.work/bus.db); memory -> process-wide InMemoryBus;
    servicebus -> ServiceBusBus. BUS_BACKEND is accepted as an alias."""
    kind = (kind or config.get("EVENT_BUS") or config.get("BUS_BACKEND") or "local").lower()
    if kind in ("memory", "inmemory"):
        return _default.setdefault("memory", InMemoryBus())
    if kind == "servicebus":
        return _default.setdefault("sb", ServiceBusBus())
    return _default.setdefault("local", LocalBus())
