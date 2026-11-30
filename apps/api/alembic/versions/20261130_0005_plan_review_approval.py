"""Plan review and approval: plan lifecycle statuses, plan_approvals.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of the enum values for this migration.
OLD_PLAN_STATUSES = ("generated",)
NEW_PLAN_STATUSES = (
    "generated",
    "under_review",
    "changes_requested",
    "approved",
    "rejected",
    "superseded",
    "approval_revoked",
)
OLD_SOURCES = ("generated", "regenerated")
NEW_SOURCES = ("generated", "regenerated", "edited")
APPROVAL_STATUSES = ("active", "revoked", "superseded")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


# An approval must name the plan's exact version and content hash (PRD FR-APR-002).
APPROVAL_MATCHES_PLAN_FN = """
CREATE OR REPLACE FUNCTION plan_approvals_match_plan() RETURNS trigger AS $$
DECLARE
    p research_plans%ROWTYPE;
BEGIN
    SELECT * INTO p FROM research_plans WHERE id = NEW.plan_id;
    IF NOT FOUND
       OR p.task_id <> NEW.task_id
       OR p.owner_id <> NEW.owner_id
       OR p.version <> NEW.plan_version
       OR p.content_hash <> NEW.content_hash THEN
        RAISE EXCEPTION 'approval does not match plan % (version/hash/task/owner)', NEW.plan_id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

# What was approved, by whom and when can never be rewritten; an ended approval can't be
# reactivated (a new approval row is required).
APPROVAL_IMMUTABLE_FN = """
CREATE OR REPLACE FUNCTION plan_approvals_immutable() RETURNS trigger AS $$
BEGIN
    IF NEW.plan_id IS DISTINCT FROM OLD.plan_id
       OR NEW.task_id IS DISTINCT FROM OLD.task_id
       OR NEW.owner_id IS DISTINCT FROM OLD.owner_id
       OR NEW.plan_version IS DISTINCT FROM OLD.plan_version
       OR NEW.content_hash IS DISTINCT FROM OLD.content_hash
       OR NEW.approved_at IS DISTINCT FROM OLD.approved_at
       OR NEW.limits_snapshot IS DISTINCT FROM OLD.limits_snapshot
       OR (NEW.approved_by IS DISTINCT FROM OLD.approved_by AND NEW.approved_by IS NOT NULL)
       OR (OLD.status <> 'active' AND NEW.status IS DISTINCT FROM OLD.status) THEN
        RAISE EXCEPTION 'approval records are immutable (approval %)', OLD.id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.drop_constraint("ck_research_plans_status", "research_plans", type_="check")
    op.create_check_constraint(
        "ck_research_plans_status", "research_plans", _in("status", NEW_PLAN_STATUSES)
    )
    op.drop_constraint("ck_research_plans_source", "research_plans", type_="check")
    op.create_check_constraint(
        "ck_research_plans_source", "research_plans", _in("source", NEW_SOURCES)
    )
    op.add_column(
        "research_plans",
        sa.Column(
            "status_changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    # Plans generated before this lifecycle existed: every version except each task's latest
    # has been replaced by a newer one.
    op.execute(
        "UPDATE research_plans p SET status = 'superseded' WHERE p.version < "
        "(SELECT max(q.version) FROM research_plans q WHERE q.task_id = p.task_id)"
    )

    op.create_table(
        "plan_approvals",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("plan_id", sa.UUID(), nullable=False),
        sa.Column("task_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("plan_version", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("approved_by", sa.UUID(), nullable=True),
        sa.Column(
            "approved_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("limits_snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.UUID(), nullable=True),
        sa.Column("revocation_reason", sa.Text(), nullable=True),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_plan_approvals"),
        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["research_plans.id"],
            name="fk_plan_approvals_plan_id_research_plans",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["research_tasks.id"],
            name="fk_plan_approvals_task_id_research_tasks",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name="fk_plan_approvals_owner_id_users", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["approved_by"],
            ["users.id"],
            name="fk_plan_approvals_approved_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["revoked_by"],
            ["users.id"],
            name="fk_plan_approvals_revoked_by_users",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(_in("status", APPROVAL_STATUSES), name="ck_plan_approvals_status"),
        sa.CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'", name="ck_plan_approvals_content_hash"
        ),
        sa.CheckConstraint(
            "(status = 'revoked') = (revoked_at IS NOT NULL)",
            name="ck_plan_approvals_revoked_consistent",
        ),
        sa.CheckConstraint(
            "(status = 'superseded') = (superseded_at IS NOT NULL)",
            name="ck_plan_approvals_superseded_consistent",
        ),
    )
    op.create_index("ix_plan_approvals_owner_task", "plan_approvals", ["owner_id", "task_id"])
    op.create_index("ix_plan_approvals_plan", "plan_approvals", ["plan_id"])
    op.create_index(
        "uq_plan_approvals_one_active_per_task",
        "plan_approvals",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.execute(APPROVAL_MATCHES_PLAN_FN)
    op.execute(
        "CREATE TRIGGER plan_approvals_match_plan BEFORE INSERT ON plan_approvals "
        "FOR EACH ROW EXECUTE FUNCTION plan_approvals_match_plan()"
    )
    op.execute(APPROVAL_IMMUTABLE_FN)
    op.execute(
        "CREATE TRIGGER plan_approvals_immutable BEFORE UPDATE ON plan_approvals "
        "FOR EACH ROW EXECUTE FUNCTION plan_approvals_immutable()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS plan_approvals_immutable ON plan_approvals")
    op.execute("DROP FUNCTION IF EXISTS plan_approvals_immutable()")
    op.execute("DROP TRIGGER IF EXISTS plan_approvals_match_plan ON plan_approvals")
    op.execute("DROP FUNCTION IF EXISTS plan_approvals_match_plan()")
    op.drop_index("uq_plan_approvals_one_active_per_task", table_name="plan_approvals")
    op.drop_index("ix_plan_approvals_plan", table_name="plan_approvals")
    op.drop_index("ix_plan_approvals_owner_task", table_name="plan_approvals")
    op.drop_table("plan_approvals")
    op.drop_column("research_plans", "status_changed_at")
    # Review states don't exist before 0005: every plan becomes 'generated' (unapproved),
    # edited versions are labelled 'regenerated'. Plan content is untouched (the
    # immutability trigger allows status/source changes).
    op.execute("UPDATE research_plans SET status = 'generated' WHERE status <> 'generated'")
    op.execute("UPDATE research_plans SET source = 'regenerated' WHERE source = 'edited'")
    op.drop_constraint("ck_research_plans_source", "research_plans", type_="check")
    op.create_check_constraint(
        "ck_research_plans_source", "research_plans", _in("source", OLD_SOURCES)
    )
    op.drop_constraint("ck_research_plans_status", "research_plans", type_="check")
    op.create_check_constraint(
        "ck_research_plans_status", "research_plans", _in("status", OLD_PLAN_STATUSES)
    )
    # Tasks approved under 0005 have no approval record any more: return them to review.
    op.execute(
        "UPDATE research_tasks SET status = 'awaiting_approval', status_changed_at = now() "
        "WHERE status = 'approved'"
    )
