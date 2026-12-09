"""Recurring schedules: max_runs, runs_completed and a due-task index.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("research_tasks", sa.Column("max_runs", sa.Integer(), nullable=True))
    op.add_column(
        "research_tasks",
        sa.Column("runs_completed", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_check_constraint(
        op.f("ck_research_tasks_max_runs"), "research_tasks", "max_runs IS NULL OR max_runs >= 1"
    )
    op.create_check_constraint(
        op.f("ck_research_tasks_runs_completed"), "research_tasks", "runs_completed >= 0"
    )
    op.create_index(
        "ix_research_tasks_next_run_at",
        "research_tasks",
        ["next_run_at"],
        postgresql_where=sa.text("next_run_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_research_tasks_next_run_at", table_name="research_tasks")
    op.drop_constraint(op.f("ck_research_tasks_runs_completed"), "research_tasks", type_="check")
    op.drop_constraint(op.f("ck_research_tasks_max_runs"), "research_tasks", type_="check")
    op.drop_column("research_tasks", "runs_completed")
    op.drop_column("research_tasks", "max_runs")
