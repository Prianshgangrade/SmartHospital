"""Shared Alembic migration env helper for per-service and orchestrator DBs."""
from __future__ import annotations

import importlib
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from common.db import Base, database_url


def run_migrations(service_name: str, model_modules: list[str]) -> None:
    """Execute offline or online Alembic migrations for one component DB."""
    for mod in model_modules:
        importlib.import_module(mod)

    cfg = context.config
    if cfg.config_file_name is not None and cfg.get_section("loggers"):
        fileConfig(cfg.config_file_name)

    url = database_url(service_name)
    cfg.set_main_option("sqlalchemy.url", url)
    target_metadata = Base.metadata

    if context.is_offline_mode():
        context.configure(
            url=url,
            target_metadata=target_metadata,
            literal_binds=True,
            render_as_batch=url.startswith("sqlite"),
            dialect_opts={"paramstyle": "named"},
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    connectable = engine_from_config(
        cfg.get_section(cfg.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=url.startswith("sqlite"),
        )
        with context.begin_transaction():
            context.run_migrations()
