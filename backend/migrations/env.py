"""Alembic environment (async engine; URL from CCTV_DATABASE_URL)."""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.config import get_settings
from app.logging import SERVICE_MIGRATE, configure_logging
from app.models import Base
from app.services.analytics.sql_tables import analytics_metadata

config = context.config
settings = get_settings()
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    # Containers log JSON lines (CCTV_LOG_JSON / production); alembic.ini's text format is for local runs.
    if settings.logging_json:
        configure_logging(settings, SERVICE_MIGRATE)
    else:
        fileConfig(config.config_file_name, disable_existing_loggers=False)

url = config.get_main_option("sqlalchemy.url") or settings.database_url
config.set_main_option("sqlalchemy.url", url)

# Analytics tables live in PostgreSQL only with CCTV_ANALYTICS_BACKEND=sql (ClickHouse otherwise).
target_metadata = [Base.metadata, analytics_metadata] if settings.analytics_backend == "sql" else Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=url.startswith("sqlite"),
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=connection.dialect.name == "sqlite",
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(config.get_section(config.config_ini_section, {}), prefix="sqlalchemy.", poolclass=pool.NullPool)
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        do_run_migrations(connection)
        return
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
