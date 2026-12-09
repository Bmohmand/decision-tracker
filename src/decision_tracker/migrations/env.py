"""Alembic environment. Postgres: tables + version table go in DT_SCHEMA (never `public`).
SQLite (tests): no schemas, everything in the default one."""

from __future__ import annotations

import os

from alembic import context
from sqlalchemy import create_engine, pool, text

from decision_tracker.db import Base, schema_for

config = context.config


def _url() -> str:
    url = config.get_main_option("sqlalchemy.url") or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("set DATABASE_URL (and DT_SCHEMA=dt_dev for local work)")
    return url


def run_migrations_offline() -> None:
    raise RuntimeError("offline (--sql) mode is not supported; run against a database")


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    schema = schema_for(engine.dialect)
    with engine.connect() as connection:
        if schema is not None:
            # schema_for() only returns names from db.SCHEMAS, so quoting it here is safe
            connection.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
            connection.commit()
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            version_table_schema=schema,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
