"""Orchestrator short-term (checkpointer) + long-term (patient_preferences) memory (06 section 8, D22)."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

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


def make_checkpointer() -> Any:
    """MemorySaver locally/tests; PostgresSaver when DATABASE_URL is PostgreSQL and langgraph-checkpoint-postgres exists."""
    url = config.get("DATABASE_URL_ORCHESTRATOR") or config.get("DATABASE_URL") or ""
    if url.startswith("postgresql") and config.env_name() != "test":
        try:
            import psycopg  # type: ignore[import-not-found]
            from langgraph.checkpoint.postgres import PostgresSaver  # type: ignore[import-not-found]
            conn = psycopg.connect(url.replace("postgresql+psycopg://", "postgresql://", 1), autocommit=True)
            saver = PostgresSaver(conn)
            saver.setup()
            return saver
        except Exception:  # noqa: BLE001
            pass
    return MemorySaver()
