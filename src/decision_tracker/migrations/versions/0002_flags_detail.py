"""flags.detail: PR title, base/head/merge commits, and the UNDO detail or STALE before/after

Needed by the dashboard inbox (#33, #38). Nullable, so existing rows are fine.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from decision_tracker.db import JsonDoc, schema_for

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    schema = schema_for(op.get_bind().dialect)
    op.add_column("flags", sa.Column("detail", JsonDoc, nullable=True), schema=schema)


def downgrade() -> None:
    schema = schema_for(op.get_bind().dialect)
    with op.batch_alter_table("flags", schema=schema) as batch:
        batch.drop_column("detail")
