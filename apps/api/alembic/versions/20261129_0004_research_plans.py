"""Research planner: research_plans (immutable versions) and research_tasks.hints.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of the enum values at the time of this migration.
PLAN_STATUSES = ("generated",)
PLAN_SOURCES = ("generated", "regenerated")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


# A plan version is immutable once written: its content, hash, version number and task
# can never change. (Status may change in later phases, e.g. approval.)
IMMUTABLE_TRIGGER_FN = """
CREATE OR REPLACE FUNCTION research_plans_immutable() RETURNS trigger AS $$
BEGIN
    IF NEW.content IS DISTINCT FROM OLD.content
       OR NEW.content_hash IS DISTINCT FROM OLD.content_hash
       OR NEW.version IS DISTINCT FROM OLD.version
       OR NEW.task_id IS DISTINCT FROM OLD.task_id
       OR NEW.input_snapshot IS DISTINCT FROM OLD.input_snapshot THEN
        RAISE EXCEPTION 'research plan versions are immutable (plan %)', OLD.id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.add_column(
        "research_tasks",
        sa.Column(
            "hints",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.create_check_constraint(
        "ck_research_tasks_hints", "research_tasks", "jsonb_typeof(hints) = 'object'"
    )

    op.create_table(
        "research_plans",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("task_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("parent_plan_id", sa.UUID(), nullable=True),
        sa.Column("schema_version", sa.SmallInteger(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("content", postgresql.JSONB(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("input_snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("feedback", sa.Text(), nullable=True),
        sa.Column("validation", postgresql.JSONB(), nullable=False),
        sa.Column("planner_provider", sa.String(100), nullable=False),
        sa.Column("planner_model", sa.String(200), nullable=False),
        sa.Column("planner_model_id", sa.UUID(), nullable=True),
        sa.Column("routing_role", sa.String(32), nullable=False),
        sa.Column("prompt_version", sa.String(32), nullable=False),
        sa.Column("generation", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_research_plans"),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["research_tasks.id"],
            name="fk_research_plans_task_id_research_tasks",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name="fk_research_plans_owner_id_users", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["parent_plan_id"],
            ["research_plans.id"],
            name="fk_research_plans_parent_plan_id_research_plans",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["planner_model_id"],
            ["ai_models.id"],
            name="fk_research_plans_planner_model_id_ai_models",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("task_id", "version", name="uq_research_plans_task_version"),
        sa.CheckConstraint("version >= 1", name="ck_research_plans_version"),
        sa.CheckConstraint(_in("status", PLAN_STATUSES), name="ck_research_plans_status"),
        sa.CheckConstraint(_in("source", PLAN_SOURCES), name="ck_research_plans_source"),
        sa.CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'", name="ck_research_plans_content_hash"
        ),
        sa.CheckConstraint("jsonb_typeof(content) = 'object'", name="ck_research_plans_content"),
    )
    op.create_index("ix_research_plans_owner_task", "research_plans", ["owner_id", "task_id"])

    op.execute(IMMUTABLE_TRIGGER_FN)
    op.execute(
        "CREATE TRIGGER research_plans_immutable BEFORE UPDATE ON research_plans "
        "FOR EACH ROW EXECUTE FUNCTION research_plans_immutable()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS research_plans_immutable ON research_plans")
    op.execute("DROP FUNCTION IF EXISTS research_plans_immutable()")
    op.drop_index("ix_research_plans_owner_task", table_name="research_plans")
    op.drop_table("research_plans")
    op.drop_constraint("ck_research_tasks_hints", "research_tasks", type_="check")
    op.drop_column("research_tasks", "hints")
    # Tasks left in planning states keep their status: the enum already contained them
    # before this migration (PRD §8.1), so no data change is needed.
