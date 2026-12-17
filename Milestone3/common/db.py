"""SQLAlchemy 2 engine/session helpers + standard tables (outbox, processed_events, audit_log, failed_work, idempotency_keys)."""
from __future__ import annotations

import contextlib
import re
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from fastapi import Request
from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint, create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from common import config, metrics


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def new_id(prefix: str = "") -> str:
    return prefix + uuid.uuid4().hex[:12]


def service_key(service_name: str) -> str:
    """'bed-ward-service' -> 'BED_WARD'; 'orchestrator' -> 'ORCHESTRATOR'."""
    s = re.sub(r"-service$", "", service_name)
    return s.replace("-", "_").upper()


def database_url(service_name: str) -> str:
    url = config.get("DATABASE_URL_" + service_key(service_name)) or config.get("DATABASE_URL")
    if url:
        if url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+psycopg://", 1)
        return url
    path = config.work_dir("db", f"{service_key(service_name).lower()}.db")
    return f"sqlite:///{path.as_posix()}"


def _attach_db_metrics(eng: Engine, svc_name: str) -> Engine:
    @event.listens_for(eng, "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany):  # pragma: no cover - hook
        conn.info.setdefault("_sh_qstart", []).append(time.perf_counter())

    @event.listens_for(eng, "after_cursor_execute")
    def _after(conn, cursor, statement, parameters, context, executemany):  # pragma: no cover - hook
        stack = conn.info.get("_sh_qstart")
        if stack:
            metrics.record_db_query((time.perf_counter() - stack.pop()) * 1000.0, service=svc_name, ok=True)

    @event.listens_for(eng, "handle_error")
    def _err(ctx):  # pragma: no cover - hook
        conn = getattr(ctx, "connection", None)
        stack = conn.info.get("_sh_qstart") if conn is not None else None
        dur = (time.perf_counter() - stack.pop()) * 1000.0 if stack else 0.0
        metrics.record_db_query(dur, service=svc_name, ok=False)

    return eng


def make_engine(service_name: str | None = None, url: str | None = None) -> Engine:
    svc = service_name or config.service_name()
    url = url or database_url(svc)
    if url.startswith("sqlite"):
        kw: dict[str, Any] = {"connect_args": {"check_same_thread": False, "timeout": 30}}
        if url in ("sqlite://", "sqlite:///:memory:", "sqlite+pysqlite://"):
            kw["poolclass"] = StaticPool
        eng = create_engine(url, **kw)

        @event.listens_for(eng, "connect")
        def _pragma(dbapi_con, _rec):  # pragma: no cover
            cur = dbapi_con.cursor()
            try:
                cur.execute("PRAGMA journal_mode=WAL")
            except Exception:
                pass
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
        return _attach_db_metrics(eng, svc)
    return _attach_db_metrics(create_engine(url, pool_pre_ping=True), svc)


def make_session_factory(engine: Engine) -> sessionmaker:
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=True)


def create_all(engine: Engine) -> None:
    Base.metadata.create_all(engine)


@contextlib.contextmanager
def session_scope(factory: sessionmaker) -> Iterator[Session]:
    """Commit on success, rollback on error."""
    s = factory()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def get_session(request: Request) -> Iterator[Session]:
    """FastAPI dependency. Endpoints must call session.commit() themselves (outbox rows ride the same transaction)."""
    s: Session = request.app.state.session_factory()
    try:
        yield s
    finally:
        s.close()


def grant_app_role(*_a: Any, **_k: Any) -> None:  # no-op locally
    return None


# ---- standard tables -------------------------------------------------------
class Outbox(Base):
    __tablename__ = "outbox"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(40), unique=True)
    event_type: Mapped[str] = mapped_column(String(64))
    topic: Mapped[str] = mapped_column(String(64))
    payload_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(200), nullable=True)


class ProcessedEvent(Base):
    __tablename__ = "processed_events"
    event_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    consumer: Mapped[str] = mapped_column(String(64), primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"
    audit_id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: new_id("a-"))
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    actor_sub: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    via: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(8))  # read|write|deny
    resource_type: Mapped[str | None] = mapped_column(String(48), nullable=True)
    resource_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    patient_ref: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    purpose: Mapped[str | None] = mapped_column(String(48), nullable=True)
    outcome: Mapped[str] = mapped_column(String(16), default="success")  # success|failure
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    trace_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)


class FailedWork(Base):
    __tablename__ = "failed_work"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16))  # event|notification|approval|job
    ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    detail: Mapped[str | None] = mapped_column(String(300), nullable=True)
    envelope_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(12), default="failed")  # failed|resolved|discarded
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"
    __table_args__ = (UniqueConstraint("key", "actor_sub", "method", "route"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(64))
    actor_sub: Mapped[str] = mapped_column(String(64))
    method: Mapped[str] = mapped_column(String(8))
    route: Mapped[str] = mapped_column(String(200))
    request_hash: Mapped[str] = mapped_column(String(64))
    status_code: Mapped[int] = mapped_column(Integer)
    response_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


def add_failed_work(session: Session, kind: str, ref: str | None, error_code: str | None, detail: str | None = None,
                    envelope_json: str | None = None, attempts: int = 1) -> FailedWork:
    fw = FailedWork(kind=kind, ref=ref, error_code=error_code, detail=(detail or "")[:300] or None,
                    envelope_json=envelope_json, attempts=attempts)
    session.add(fw)
    return fw
