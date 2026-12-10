"""Index captured sources by owner and fetch time (Browser Manager recent-source stats).

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-12
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        op.f("ix_captured_sources_owner_fetched_at"),
        "captured_sources",
        ["owner_id", "fetched_at"],
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_captured_sources_owner_fetched_at"), table_name="captured_sources")
