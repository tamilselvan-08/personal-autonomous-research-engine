"""What changed since the previous completed run (run_changes).

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Backstop for the change guard: both runs belong to the owner and the same task and are
# completed, and every [Sn] / [Pn] in the summary is a captured source of the latest / previous
# run. The summary may hold no links at all.
GUARD_FN = r"""
CREATE OR REPLACE FUNCTION run_changes_guard() RETURNS trigger AS $$
DECLARE
    m text[];
    target uuid;
BEGIN
    IF NEW.run_id = NEW.previous_run_id OR NOT EXISTS (
        SELECT 1 FROM task_runs a JOIN task_runs b ON a.task_id = b.task_id
        WHERE a.id = NEW.run_id AND b.id = NEW.previous_run_id
          AND a.owner_id = NEW.owner_id AND b.owner_id = NEW.owner_id
          AND a.status = 'completed' AND b.status = 'completed'
    ) THEN
        RAISE EXCEPTION 'run change % must compare two completed runs of one task and owner',
            NEW.run_id USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.summary_markdown IS NULL THEN
        RETURN NEW;
    END IF;
    IF NEW.summary_markdown ~* '(https?://|www\.|javascript:|data:|\]\()' THEN
        RAISE EXCEPTION 'run change summary may not contain links'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    FOR m IN SELECT regexp_matches(NEW.summary_markdown, '\[([SP])([0-9]+)\]', 'g')
    LOOP
        target := CASE WHEN m[1] = 'S' THEN NEW.run_id ELSE NEW.previous_run_id END;
        IF NOT EXISTS (
            SELECT 1 FROM captured_sources
            WHERE run_id = target AND status = 'captured' AND citation_number = m[2]::int
        ) THEN
            RAISE EXCEPTION 'run change summary cites [%] which is not a captured source',
                m[1] || m[2] USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.create_table(
        "run_changes",
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("previous_run_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("diff", postgresql.JSONB(), nullable=False),
        sa.Column("summary_markdown", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.String(40), nullable=True),
        sa.Column("call_id", sa.UUID(), nullable=True),
        sa.Column("provider_name", sa.String(120), nullable=True),
        sa.Column("model_identifier", sa.String(200), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("run_id", name="pk_run_changes"),
        sa.ForeignKeyConstraint(
            ["run_id"], ["task_runs.id"], name="fk_run_changes_run_id_task_runs", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["previous_run_id"],
            ["task_runs.id"],
            name="fk_run_changes_previous_run_id_task_runs",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name="fk_run_changes_owner_id_users", ondelete="CASCADE"
        ),
    )
    op.create_index("ix_run_changes_owner_id", "run_changes", ["owner_id"])
    op.execute(GUARD_FN)
    op.execute(
        "CREATE TRIGGER run_changes_guard BEFORE INSERT ON run_changes "
        "FOR EACH ROW EXECUTE FUNCTION run_changes_guard()"
    )
    # pare_reject_update() comes from 0009.
    op.execute(
        "CREATE TRIGGER run_changes_immutable BEFORE UPDATE ON run_changes "
        "FOR EACH ROW EXECUTE FUNCTION pare_reject_update()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS run_changes_immutable ON run_changes")
    op.execute("DROP TRIGGER IF EXISTS run_changes_guard ON run_changes")
    op.execute("DROP FUNCTION IF EXISTS run_changes_guard()")
    op.drop_index("ix_run_changes_owner_id", table_name="run_changes")
    op.drop_table("run_changes")
