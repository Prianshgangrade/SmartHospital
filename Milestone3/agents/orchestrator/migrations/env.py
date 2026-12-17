"""Alembic migration environment."""
from __future__ import annotations

from common.alembic_env import run_migrations

run_migrations('orchestrator', ['agents.orchestrator.models', 'agents.orchestrator.memory'])
