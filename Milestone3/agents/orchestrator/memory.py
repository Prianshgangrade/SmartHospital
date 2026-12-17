"""Orchestrator short-term (checkpointer) + long-term (patient_preferences) memory (06 section 8, D22)."""
from __future__ import annotations

import asyncio
import base64
import json
import re
from collections.abc import Iterator, Sequence
from datetime import datetime
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from langgraph.checkpoint.memory import MemorySaver
from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column, sessionmaker

from agents.base.models import Preferences
from agents.orchestrator.rest import Rest
from common import config
from common.db import Base, session_scope, utcnow
from common.errors import AppError

LANG_CODES = {
    "english": "en",
    "hindi": "hi",
    "tamil": "ta",
    "telugu": "te",
    "bengali": "bn",
    "marathi": "mr",
}
_CH_RE = re.compile(
    r"\b(call|contact|remind|message|text)\b.{0,30}\b(by|on|via|through)\b.{0,10}\b(sms|text|email|e-?mail|push|app)\b",
    re.IGNORECASE,
)
_LANG_RE = re.compile(
    r"\b(speak|reply|answer|talk|write)\b.{0,20}\b(in|to me in)\b\s+(english|hindi|tamil|telugu|bengali|marathi)\b",
    re.IGNORECASE,
)


class PatientPreference(Base):
    __tablename__ = "patient_preferences"
    patient_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    reminder_channel: Mapped[str | None] = mapped_column(String(12), nullable=True)
    consent_ok_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    source_run_id: Mapped[str | None] = mapped_column(String(40), nullable=True)


def detect_preference(message: str) -> dict[str, str] | None:
    """Deterministic preference detection (no LLM, 06 section 8 rule 2)."""
    text = message or ""
    out: dict[str, str] = {}
    m_ch = _CH_RE.search(text)
    if m_ch:
        raw = m_ch.group(3).lower().replace("-", "")
        if raw == "text":
            raw = "sms"
        elif raw == "app":
            raw = "push"
        out["reminder_channel"] = raw
    m_lang = _LANG_RE.search(text)
    if m_lang:
        out["language"] = LANG_CODES[m_lang.group(3).lower()]
    return out or None


def get_preferences(sf: sessionmaker, patient_id: str | None) -> Preferences | None:
    if not patient_id:
        return None
    with session_scope(sf) as s:
        row = s.get(PatientPreference, patient_id)
        if row is None:
            return None
        ch = row.reminder_channel if row.reminder_channel in ("sms", "email") else None
        return Preferences(language=row.language, reminder_channel=ch)


def _consent_allows_pref(rest: Rest, patient_id: str, token: str | None) -> bool:
    try:
        d = rest.request("GET", "PATIENT", f"/v1/patients/{patient_id}/consent", token)
    except AppError:
        return False
    ai_ok = d.get("ai_assistance")
    pref_ok = d.get("preference_storage")
    return bool(ai_ok is not False and pref_ok is True)


def save_preference(
    sf: sessionmaker,
    rest: Rest,
    patient_id: str,
    token: str | None,
    update: dict[str, str],
    run_id: str,
) -> bool:
    """Save only when patient consents (ai_assistance & preference_storage == true)."""
    if not update or not _consent_allows_pref(rest, patient_id, token):
        return False
    now = utcnow()
    with session_scope(sf) as s:
        row = s.get(PatientPreference, patient_id)
        if row is None:
            row = PatientPreference(patient_id=patient_id, consent_ok_at=now, updated_at=now, source_run_id=run_id)
            s.add(row)
        if update.get("language"):
            row.language = update["language"]
        if update.get("reminder_channel"):
            row.reminder_channel = update["reminder_channel"]
        row.consent_ok_at = now
        row.updated_at = now
        row.source_run_id = run_id
    return True


def purge_patient_memory(sf: sessionmaker, patient_id: str) -> int:
    with session_scope(sf) as s:
        row = s.get(PatientPreference, patient_id)
        if row is None:
            return 0
        s.delete(row)
        return 1


class PostgresJsonSaver(BaseCheckpointSaver):
    """Durable PostgreSQL checkpointer using psycopg when langgraph-checkpoint-postgres is absent."""

    def __init__(self, dsn: str | None = None, *, conn: Any = None):
        super().__init__()
        self._dsn = (dsn or "").replace("postgresql+psycopg://", "postgresql://", 1)
        self._conn = conn
        self._ensure_schema()

    def _get_conn(self) -> Any:
        if self._conn is None:
            import psycopg
            self._conn = psycopg.connect(self._dsn, autocommit=True)
        return self._conn

    def _ensure_schema(self) -> None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS lg_checkpoints (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL DEFAULT '',
                    checkpoint_id TEXT NOT NULL,
                    parent_checkpoint_id TEXT NULL,
                    type TEXT NOT NULL,
                    checkpoint_b64 TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS lg_writes (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL DEFAULT '',
                    checkpoint_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    idx INTEGER NOT NULL,
                    channel TEXT NOT NULL,
                    type TEXT NOT NULL,
                    value_b64 TEXT NOT NULL,
                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
                )
                """
            )

    def get_tuple(self, config_: RunnableConfig) -> CheckpointTuple | None:
        tid = str(config_["configurable"]["thread_id"])
        ns = config_["configurable"].get("checkpoint_ns", "")
        cid = get_checkpoint_id(config_)
        conn = self._get_conn()
        with conn.cursor() as cur:
            if cid:
                cur.execute(
                    "SELECT thread_id, checkpoint_id, parent_checkpoint_id, type, checkpoint_b64, metadata_json "
                    "FROM lg_checkpoints WHERE thread_id = %s AND checkpoint_ns = %s AND checkpoint_id = %s",
                    (tid, ns, cid),
                )
            else:
                cur.execute(
                    "SELECT thread_id, checkpoint_id, parent_checkpoint_id, type, checkpoint_b64, metadata_json "
                    "FROM lg_checkpoints WHERE thread_id = %s AND checkpoint_ns = %s ORDER BY checkpoint_id DESC LIMIT 1",
                    (tid, ns),
                )
            row = cur.fetchone()
            if not row:
                return None
            r_tid, r_cid, p_cid, typ, b64, meta_json = row
            out_cfg: RunnableConfig = {
                "configurable": {"thread_id": r_tid, "checkpoint_ns": ns, "checkpoint_id": r_cid}
            }
            cur.execute(
                "SELECT task_id, channel, type, value_b64 FROM lg_writes "
                "WHERE thread_id = %s AND checkpoint_ns = %s AND checkpoint_id = %s ORDER BY idx",
                (r_tid, ns, r_cid),
            )
            writes = [
                (task_id, ch, self.serde.loads_typed((wt, base64.b64decode(vb64.encode("ascii")))))
                for task_id, ch, wt, vb64 in cur.fetchall()
            ]
        return CheckpointTuple(
            config=out_cfg,
            checkpoint=self.serde.loads_typed((typ, base64.b64decode(b64.encode("ascii")))),
            metadata=json.loads(meta_json) if meta_json else {},
            parent_config=(
                {"configurable": {"thread_id": r_tid, "checkpoint_ns": ns, "checkpoint_id": p_cid}}
                if p_cid
                else None
            ),
            pending_writes=writes,
        )

    def put(
        self,
        config_: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        tid = str(config_["configurable"]["thread_id"])
        ns = config_["configurable"].get("checkpoint_ns", "")
        typ, raw = self.serde.dumps_typed(checkpoint)
        b64 = base64.b64encode(raw).decode("ascii")
        meta = json.dumps(get_checkpoint_metadata(config_, metadata), ensure_ascii=False)
        parent_id = config_["configurable"].get("checkpoint_id")
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO lg_checkpoints
                    (thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, checkpoint_b64, metadata_json)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (thread_id, checkpoint_ns, checkpoint_id) DO UPDATE SET
                    parent_checkpoint_id = EXCLUDED.parent_checkpoint_id,
                    type = EXCLUDED.type,
                    checkpoint_b64 = EXCLUDED.checkpoint_b64,
                    metadata_json = EXCLUDED.metadata_json
                """,
                (tid, ns, checkpoint["id"], parent_id, typ, b64, meta),
            )
        return {"configurable": {"thread_id": tid, "checkpoint_ns": ns, "checkpoint_id": checkpoint["id"]}}

    def put_writes(
        self,
        config_: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        tid = str(config_["configurable"]["thread_id"])
        ns = config_["configurable"].get("checkpoint_ns", "")
        cid = str(config_["configurable"]["checkpoint_id"])
        conn = self._get_conn()
        with conn.cursor() as cur:
            for idx, (ch, val) in enumerate(writes):
                typ, raw = self.serde.dumps_typed(val)
                b64 = base64.b64encode(raw).decode("ascii")
                cur.execute(
                    """
                    INSERT INTO lg_writes
                        (thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, type, value_b64)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (thread_id, checkpoint_ns, checkpoint_id, task_id, idx) DO UPDATE SET
                        channel = EXCLUDED.channel,
                        type = EXCLUDED.type,
                        value_b64 = EXCLUDED.value_b64
                    """,
                    (tid, ns, cid, task_id, idx, ch, typ, b64),
                )

    def list(
        self,
        config_: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        if not config_:
            return
        tid = str(config_["configurable"]["thread_id"])
        ns = config_["configurable"].get("checkpoint_ns", "")
        conn = self._get_conn()
        sql = (
            "SELECT checkpoint_id FROM lg_checkpoints WHERE thread_id = %s AND checkpoint_ns = %s "
            "ORDER BY checkpoint_id DESC"
        )
        params: list[Any] = [tid, ns]
        if limit:
            sql += " LIMIT %s"
            params.append(limit)
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            cids = [r[0] for r in cur.fetchall()]
        for cid in cids:
            tup = self.get_tuple({"configurable": {"thread_id": tid, "checkpoint_ns": ns, "checkpoint_id": cid}})
            if tup is not None:
                yield tup

    async def aget_tuple(self, config_: RunnableConfig) -> CheckpointTuple | None:
        return await asyncio.to_thread(self.get_tuple, config_)

    async def aput(
        self,
        config_: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return await asyncio.to_thread(self.put, config_, checkpoint, metadata, new_versions)

    async def aput_writes(
        self,
        config_: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        await asyncio.to_thread(self.put_writes, config_, writes, task_id, task_path)

    async def alist(
        self,
        config_: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Any:
        for item in self.list(config_, filter=filter, before=before, limit=limit):
            yield item


def make_checkpointer() -> Any:
    """PostgresSaver / PostgresJsonSaver when DATABASE_URL is PostgreSQL, SqliteSaver locally, MemorySaver in tests."""
    url = config.get("DATABASE_URL_ORCHESTRATOR") or config.get("DATABASE_URL") or ""
    if url.startswith("postgresql") and config.env_name() != "test":
        try:
            import psycopg
            from langgraph.checkpoint.postgres import PostgresSaver  # type: ignore[import-not-found]
            conn = psycopg.connect(url.replace("postgresql+psycopg://", "postgresql://", 1), autocommit=True)
            saver = PostgresSaver(conn)
            saver.setup()
            return saver
        except ImportError:
            return PostgresJsonSaver(url)
        except Exception:  # noqa: BLE001
            pass
    if config.env_name() != "test":
        try:
            import sqlite3

            from langgraph.checkpoint.sqlite import SqliteSaver
            ckpt_path = config.work_dir("checkpoints.db")
            conn = sqlite3.connect(str(ckpt_path), check_same_thread=False)
            saver = SqliteSaver(conn)
            saver.setup()
            return saver
        except Exception:  # noqa: BLE001
            pass
    return MemorySaver()
