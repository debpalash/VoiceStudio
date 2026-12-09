"""Contextual neighbor filters on pronunciation entries.

Revision ID: 0020_pronunciation_context
Revises: 0019_list_sort_indexes

Adds ``preceded_by`` and ``followed_by`` (``''`` = unconditional entry,
matching prior behaviour). Additive and idempotent: existing rows keep ``''``
so every existing dictionary behaves identically, and a DB whose ``_BASE_SCHEMA``
already declared the columns is untouched. ``_reconcile_additive_columns`` adds
the same columns where Alembic cannot run.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020_pronunciation_context"
down_revision: str | None = "0019_list_sort_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    have = {r[1] for r in op.get_bind().execute(
        sa.text("PRAGMA table_info(pronunciation_entries)")
    ).fetchall()}
    if not have:
        return
    if "preceded_by" not in have:
        op.execute(
            "ALTER TABLE pronunciation_entries ADD COLUMN preceded_by TEXT NOT NULL DEFAULT ''"
        )
    if "followed_by" not in have:
        op.execute(
            "ALTER TABLE pronunciation_entries ADD COLUMN followed_by TEXT NOT NULL DEFAULT ''"
        )


def downgrade() -> None:
    """Keep user-authored contextual entries on downgrade (additive migration)."""
