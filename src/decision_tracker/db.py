"""SQLAlchemy models for the spec 01 tables (docs/specs/01-assumptions.md, "Storage").

`store.py` reads and writes these (decision 0006). Alembic manages them
(`alembic upgrade head`). The models carry no schema; the Postgres schema is picked at runtime by
`DT_SCHEMA` (`dt` or `dt_dev`, decision 0005) through `schema_translate_map`. SQLite (tests) has
no schemas, so the tables live in the default one there.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Enum, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMAS = ("dt", "dt_dev")
DEFAULT_SCHEMA = "dt_dev"

# JSON on SQLite, jsonb on Postgres (spec 01 says jsonb); no Postgres-only behaviour relied on
JsonDoc = JSON().with_variant(JSONB(), "postgresql")


def target_schema() -> str:
    """The schema named by DT_SCHEMA. Defaults to `dt_dev` so local runs never hit `dt`."""
    schema = os.environ.get("DT_SCHEMA", DEFAULT_SCHEMA)
    if schema not in SCHEMAS:
        raise ValueError(f"DT_SCHEMA must be one of {SCHEMAS}, got {schema!r}")
    return schema


def schema_for(dialect: Dialect) -> str | None:
    """Schema to use on this dialect: DT_SCHEMA on Postgres, none on SQLite."""
    return None if dialect.name == "sqlite" else target_schema()


def _now() -> datetime:
    return datetime.now(UTC)


def _enum(name: str, *values: str) -> Enum:
    # a CHECK constraint instead of a native Postgres enum, so SQLite behaves the same
    return Enum(*values, name=name, native_enum=False, create_constraint=True, length=16)


class Base(DeclarativeBase):
    pass


class Repo(Base):
    __tablename__ = "repos"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    full_name: Mapped[str] = mapped_column(String(200), unique=True)


class Decision(Base):
    __tablename__ = "decisions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repos.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    scope_path: Mapped[str] = mapped_column(String(500), index=True)
    symbol: Mapped[str | None] = mapped_column(String(200))
    level: Mapped[str] = mapped_column(String(16))
    anchor: Mapped[dict[str, Any]] = mapped_column(JsonDoc)
    reason: Mapped[str | None] = mapped_column(Text)
    reason_source: Mapped[str | None] = mapped_column(String(40))
    origin_login: Mapped[str | None] = mapped_column(String(100))
    origin_commit: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(
        _enum("decision_status", "pending", "approved", "stale", "superseded", "retired"),
        default="pending",
    )
    approved_by: Mapped[str | None] = mapped_column(String(100))
    branch: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Assumption(Base):
    __tablename__ = "assumptions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    decision_id: Mapped[str] = mapped_column(ForeignKey("decisions.id"), index=True)
    statement: Mapped[str] = mapped_column(Text)
    check_type: Mapped[str | None] = mapped_column(String(40))  # none = prose only
    check_params: Mapped[dict[str, Any] | None] = mapped_column(JsonDoc)
    reads: Mapped[list[str] | None] = mapped_column(JsonDoc)
    provenance: Mapped[str] = mapped_column(_enum("assumption_provenance", "human", "agent", "llm"))
    status: Mapped[str] = mapped_column(
        _enum("assumption_status", "pending", "approved", "rejected"), default="pending"
    )
    branch: Mapped[str | None] = mapped_column(String(200))
    approved_by: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Evaluation(Base):
    __tablename__ = "evaluations"
    assumption_id: Mapped[int] = mapped_column(ForeignKey("assumptions.id"), primary_key=True)
    commit: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str] = mapped_column(_enum("evaluation_value", "true", "false", "unknown"))
    detail: Mapped[str | None] = mapped_column(Text)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Flag(Base):
    __tablename__ = "flags"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repos.id"), index=True)
    pr_number: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(_enum("flag_kind", "undo", "stale"))
    decision_id: Mapped[str] = mapped_column(ForeignKey("decisions.id"))
    assumption_id: Mapped[int | None] = mapped_column(ForeignKey("assumptions.id"))
    state: Mapped[str] = mapped_column(
        _enum("flag_state", "open", "dismissed", "resolved"), default="open"
    )
    resolved_by: Mapped[str | None] = mapped_column(String(100))
    # PR title, base/head/merge commits; undo: check detail; stale: before/after (migration 0002)
    detail: Mapped[dict[str, Any] | None] = mapped_column(JsonDoc)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo_id: Mapped[int | None] = mapped_column(ForeignKey("repos.id"), index=True)
    type: Mapped[str] = mapped_column(String(80))
    payload: Mapped[dict[str, Any]] = mapped_column(JsonDoc)
    actor_login: Mapped[str | None] = mapped_column(String(100))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
