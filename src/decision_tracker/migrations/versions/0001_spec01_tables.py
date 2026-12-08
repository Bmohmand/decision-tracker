"""spec 01 tables: repos, decisions, assumptions, evaluations, flags, events

The tables go in the schema named by DT_SCHEMA (`dt` or `dt_dev`) on Postgres; env.py creates
that schema first. SQLite has no schemas, so there they go in the default one.

Revision ID: 0001
Revises:
Create Date: 2026-11-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from decision_tracker.db import JsonDoc, schema_for

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=16)


def _ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False)


def upgrade() -> None:
    schema = schema_for(op.get_bind().dialect)
    p = f"{schema}." if schema else ""

    op.create_table(
        "repos",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("full_name", sa.String(200), nullable=False, unique=True),
        schema=schema,
    )
    op.create_table(
        "decisions",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("repo_id", sa.Integer(), sa.ForeignKey(f"{p}repos.id"), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("scope_path", sa.String(500), nullable=False),
        sa.Column("symbol", sa.String(200)),
        sa.Column("level", sa.String(16), nullable=False),
        sa.Column("anchor", JsonDoc, nullable=False),
        sa.Column("reason", sa.Text()),
        sa.Column("reason_source", sa.String(40)),
        sa.Column("origin_login", sa.String(100)),
        sa.Column("origin_commit", sa.String(40)),
        sa.Column(
            "status",
            _enum("decision_status", "pending", "approved", "stale", "superseded", "retired"),
            nullable=False,
        ),
        sa.Column("approved_by", sa.String(100)),
        sa.Column("branch", sa.String(200)),
        _ts("created_at"),
        schema=schema,
    )
    op.create_index("ix_decisions_repo_id", "decisions", ["repo_id"], schema=schema)
    op.create_index("ix_decisions_scope_path", "decisions", ["scope_path"], schema=schema)

    op.create_table(
        "assumptions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("decision_id", sa.String(32), sa.ForeignKey(f"{p}decisions.id"), nullable=False),
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("check_type", sa.String(40)),
        sa.Column("check_params", JsonDoc),
        sa.Column("reads", JsonDoc),
        sa.Column(
            "provenance", _enum("assumption_provenance", "human", "agent", "llm"), nullable=False
        ),
        sa.Column(
            "status", _enum("assumption_status", "pending", "approved", "rejected"), nullable=False
        ),
        sa.Column("branch", sa.String(200)),
        sa.Column("approved_by", sa.String(100)),
        _ts("created_at"),
        schema=schema,
    )
    op.create_index("ix_assumptions_decision_id", "assumptions", ["decision_id"], schema=schema)

    op.create_table(
        "evaluations",
        sa.Column(
            "assumption_id", sa.Integer(), sa.ForeignKey(f"{p}assumptions.id"), primary_key=True
        ),
        sa.Column("commit", sa.String(40), primary_key=True),
        sa.Column("value", _enum("evaluation_value", "true", "false", "unknown"), nullable=False),
        sa.Column("detail", sa.Text()),
        _ts("evaluated_at"),
        schema=schema,
    )

    op.create_table(
        "flags",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("repo_id", sa.Integer(), sa.ForeignKey(f"{p}repos.id"), nullable=False),
        sa.Column("pr_number", sa.Integer(), nullable=False),
        sa.Column("kind", _enum("flag_kind", "undo", "stale"), nullable=False),
        sa.Column("decision_id", sa.String(32), sa.ForeignKey(f"{p}decisions.id"), nullable=False),
        sa.Column("assumption_id", sa.Integer(), sa.ForeignKey(f"{p}assumptions.id")),
        sa.Column("state", _enum("flag_state", "open", "dismissed", "resolved"), nullable=False),
        sa.Column("resolved_by", sa.String(100)),
        _ts("created_at"),
        schema=schema,
    )
    op.create_index("ix_flags_repo_id", "flags", ["repo_id"], schema=schema)

    op.create_table(
        "events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("repo_id", sa.Integer(), sa.ForeignKey(f"{p}repos.id")),
        sa.Column("type", sa.String(80), nullable=False),
        sa.Column("payload", JsonDoc, nullable=False),
        sa.Column("actor_login", sa.String(100)),
        _ts("received_at"),
        schema=schema,
    )
    op.create_index("ix_events_repo_id", "events", ["repo_id"], schema=schema)


def downgrade() -> None:
    schema = schema_for(op.get_bind().dialect)
    for table in ("events", "flags", "evaluations", "assumptions", "decisions", "repos"):
        op.drop_table(table, schema=schema)
