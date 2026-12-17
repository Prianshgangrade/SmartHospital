"""Alembic migration environment."""
from __future__ import annotations

from common.alembic_env import run_migrations

run_migrations('doctor-staff-service', ['services.doctor_staff.app.models'])
