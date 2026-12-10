"""Pause and resume a recurring schedule (research_tasks.schedule_paused_at).

A paused schedule keeps its interval, max_runs and runs_completed; the sweep skips it.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "research_tasks",
        sa.Column("schedule_paused_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_research_tasks_schedule_paused"),
        "research_tasks",
        "schedule_paused_at IS NULL OR schedule_interval_minutes IS NOT NULL",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_research_tasks_schedule_paused"), "research_tasks", type_="check")
    op.drop_column("research_tasks", "schedule_paused_at")
