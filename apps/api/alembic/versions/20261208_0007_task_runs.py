"""Task runs (execution of an approved plan) and task schedule fields.

PostgreSQL is the source of truth for every run: Redis/ARQ only carries "please work on run
X" messages, and the worker's sweeper rebuilds them from this table if Redis loses them.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of the enum values for this migration.
RUN_STATUSES = ("queued", "running", "completed", "failed", "cancelled")
RUN_TRIGGERS = ("manual", "schedule")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


# A run may only execute exactly what was approved: an active approval of this plan
# version and hash, for this task and owner.
RUN_MATCHES_APPROVAL_FN = """
CREATE OR REPLACE FUNCTION task_runs_match_approval() RETURNS trigger AS $$
DECLARE
    a plan_approvals%ROWTYPE;
BEGIN
    SELECT * INTO a FROM plan_approvals WHERE id = NEW.approval_id;
    IF NOT FOUND
       OR a.status <> 'active'
       OR a.plan_id <> NEW.plan_id
       OR a.task_id <> NEW.task_id
       OR a.owner_id <> NEW.owner_id
       OR a.plan_version <> NEW.plan_version
       OR a.content_hash <> NEW.content_hash THEN
        RAISE EXCEPTION 'run does not match an active approval (approval %)', NEW.approval_id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.create_table(
        "task_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("task_id", sa.UUID(), nullable=False),
        sa.Column("plan_id", sa.UUID(), nullable=False),
        sa.Column("approval_id", sa.UUID(), nullable=False),
        sa.Column("plan_version", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column(
            "scheduled_for",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("attempt", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.SmallInteger(), nullable=False),
        sa.Column("lease_owner", sa.String(200), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("enqueued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("arq_job_id", sa.String(100), nullable=True),
        sa.Column("current_step", sa.String(64), nullable=True),
        sa.Column(
            "checkpoint",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("checkpoint_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_task_runs"),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name="fk_task_runs_owner_id_users", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["research_tasks.id"],
            name="fk_task_runs_task_id_research_tasks",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["research_plans.id"],
            name="fk_task_runs_plan_id_research_plans",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["approval_id"],
            ["plan_approvals.id"],
            name="fk_task_runs_approval_id_plan_approvals",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(_in("status", RUN_STATUSES), name="ck_task_runs_status"),
        sa.CheckConstraint(_in("trigger", RUN_TRIGGERS), name="ck_task_runs_trigger"),
        sa.CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="ck_task_runs_content_hash"),
        sa.CheckConstraint(
            "max_attempts >= 1 AND attempt >= 0 AND attempt <= max_attempts",
            name="ck_task_runs_attempts",
        ),
        sa.CheckConstraint(
            "(status = 'running') = (lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)",
            name="ck_task_runs_lease_consistent",
        ),
        sa.CheckConstraint(
            "(status IN ('completed', 'failed', 'cancelled')) = (finished_at IS NOT NULL)",
            name="ck_task_runs_finished_consistent",
        ),
        sa.CheckConstraint(
            "status <> 'failed' OR error_code IS NOT NULL", name="ck_task_runs_failed_has_error"
        ),
        sa.CheckConstraint("jsonb_typeof(checkpoint) = 'object'", name="ck_task_runs_checkpoint"),
    )
    op.create_index(
        "uq_task_runs_one_active_per_task",
        "task_runs",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_index("ix_task_runs_status_scheduled", "task_runs", ["status", "scheduled_for"])
    op.create_index(
        "ix_task_runs_owner_task_created", "task_runs", ["owner_id", "task_id", "created_at"]
    )
    op.execute(RUN_MATCHES_APPROVAL_FN)
    op.execute(
        "CREATE TRIGGER task_runs_match_approval BEFORE INSERT ON task_runs "
        "FOR EACH ROW EXECUTE FUNCTION task_runs_match_approval()"
    )

    # Recurring schedule (stored now; the scheduler that reads it is a later phase).
    op.add_column(
        "research_tasks", sa.Column("schedule_interval_minutes", sa.Integer(), nullable=True)
    )
    op.add_column(
        "research_tasks", sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_check_constraint(
        "ck_research_tasks_schedule_interval",
        "research_tasks",
        "schedule_interval_minutes IS NULL OR schedule_interval_minutes >= 15",
    )
    op.create_check_constraint(
        "ck_research_tasks_schedule_consistent",
        "research_tasks",
        "(schedule_interval_minutes IS NULL) = (next_run_at IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_research_tasks_schedule_consistent", "research_tasks", type_="check")
    op.drop_constraint("ck_research_tasks_schedule_interval", "research_tasks", type_="check")
    op.drop_column("research_tasks", "next_run_at")
    op.drop_column("research_tasks", "schedule_interval_minutes")

    op.execute("DROP TRIGGER IF EXISTS task_runs_match_approval ON task_runs")
    op.execute("DROP FUNCTION IF EXISTS task_runs_match_approval()")
    op.drop_index("ix_task_runs_owner_task_created", table_name="task_runs")
    op.drop_index("ix_task_runs_status_scheduled", table_name="task_runs")
    op.drop_index("uq_task_runs_one_active_per_task", table_name="task_runs")
    op.drop_table("task_runs")
    # Without runs, execution states have nothing behind them: those tasks return to
    # 'approved' (their approval is untouched), so they can be run again after an upgrade.
    op.execute(
        "UPDATE research_tasks SET status = 'approved', status_changed_at = now() "
        "WHERE status IN ('queued', 'running', 'paused', 'completed', 'failed')"
    )
