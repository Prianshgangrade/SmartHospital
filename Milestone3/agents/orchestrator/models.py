"""Orchestrator tables (04 section 12, reduced): conversations, runs, approval_tasks, token_usage, ops_briefs.
Registered on common.db.Base so create_app(...) creates them with the standard tables."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from common.db import Base, utcnow


class Conversation(Base):
    __tablename__ = "conversations"
    conversation_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    owner_sub: Mapped[str] = mapped_column(String(64))
    owner_role: Mapped[str] = mapped_column(String(20))
    patient_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="COMPLETED")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Run(Base):
    __tablename__ = "runs"
    run_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(String(40), index=True)
    owner_sub: Mapped[str] = mapped_column(String(64))
    agent: Mapped[str | None] = mapped_column(String(20), nullable=True)
    skill: Mapped[str | None] = mapped_column(String(30), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="RUNNING")
    response_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str] = mapped_column(String(64), default="")
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ApprovalTask(Base):
    __tablename__ = "approval_tasks"
    task_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(40), unique=True)
    conversation_id: Mapped[str] = mapped_column(String(40), index=True)
    agent: Mapped[str] = mapped_column(String(20))
    action_kind: Mapped[str] = mapped_column(String(26))
    required_role: Mapped[str] = mapped_column(String(20))
    patient_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    draft_ref: Mapped[str] = mapped_column(String(64))
    draft_json: Mapped[str] = mapped_column(Text)
    allowed_decisions_json: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(8), default="pending", index=True)
    decision: Mapped[str | None] = mapped_column(String(8), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    decided_by_sub: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_role: Mapped[str | None] = mapped_column(String(20), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    execute_service: Mapped[str | None] = mapped_column(String(20), nullable=True)
    execute_operation: Mapped[str | None] = mapped_column(String(40), nullable=True)
    execute_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    execute_status: Mapped[str | None] = mapped_column(String(8), nullable=True)
    correlation_id: Mapped[str] = mapped_column(String(64), default="")
    traceparent: Mapped[str | None] = mapped_column(String(55), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    due_at: Mapped[datetime] = mapped_column(DateTime)


class TokenUsage(Base):
    __tablename__ = "token_usage"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    agent: Mapped[str] = mapped_column(String(20), primary_key=True)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class OpsBrief(Base):
    __tablename__ = "ops_briefs"
    brief_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    trigger: Mapped[str] = mapped_column(String(10))
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    window_from: Mapped[datetime] = mapped_column(DateTime)
    window_to: Mapped[datetime] = mapped_column(DateTime)
    figures_json: Mapped[str] = mapped_column(Text)
    surge_active: Mapped[bool] = mapped_column(Boolean, default=False)
    surge_json: Mapped[str] = mapped_column(Text)
    occupancy_ratio: Mapped[float] = mapped_column(Float, default=0)
    p90_wait_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    recommendations_json: Mapped[str] = mapped_column(Text, default="[]")
    narrative: Mapped[str] = mapped_column(Text, default="")
    run_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    generated_by_sub: Mapped[str] = mapped_column(String(64), default="")
