"""Follow-up questions and answers on a completed report (report_messages).

Each row is one turn of a run's follow-up thread: the user's question or PARE's answer.
Answers passed the Citation Guard in code before insert; a trigger re-checks them against
the run's captured sources (like the reports backstop of 0009) and that the owner is the
run's owner. Rows are append-only.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Database backstop for follow-up answers: the owner must own the run, and an answer may cite
# and link only captured sources of that run (the same rules as reports_citation_guard).
GUARD_FN = r"""
CREATE OR REPLACE FUNCTION report_messages_guard() RETURNS trigger AS $$
DECLARE
    n text;
    u text;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM task_runs WHERE id = NEW.run_id AND owner_id = NEW.owner_id
    ) THEN
        RAISE EXCEPTION 'report message owner does not own run %', NEW.run_id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.role <> 'assistant' THEN
        RETURN NEW;
    END IF;
    FOR n IN
        SELECT (regexp_matches(NEW.content_markdown, '\[S([0-9]+)\]', 'g'))[1]
        UNION
        SELECT unnest(NEW.cited_numbers)::text
    LOOP
        IF NOT EXISTS (
            SELECT 1 FROM captured_sources
            WHERE run_id = NEW.run_id AND status = 'captured'
              AND citation_number = n::int
        ) THEN
            RAISE EXCEPTION 'answer cites [S%] which is not a captured source of run %',
                n, NEW.run_id USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    END LOOP;
    FOR u IN SELECT regexp_replace(
                 (regexp_matches(NEW.content_markdown,
                                 'https?://[^][[:space:]<>()"''`]+', 'gi'))[1],
                 '[.,;:!?]+$', '')
    LOOP
        u := replace(replace(u, '%28', '('), '%29', ')');
        IF NOT EXISTS (
            SELECT 1 FROM captured_sources
            WHERE run_id = NEW.run_id AND status = 'captured'
              AND (url = u OR final_url = u)
        ) THEN
            RAISE EXCEPTION 'answer links % which is not a captured source of run %',
                u, NEW.run_id USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.create_table(
        "report_messages",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("content_markdown", sa.Text(), nullable=False),
        sa.Column(
            "cited_numbers",
            postgresql.ARRAY(sa.Integer()),
            nullable=False,
            server_default=sa.text("'{}'::integer[]"),
        ),
        sa.Column("prompt_version", sa.String(40), nullable=True),
        sa.Column("call_id", sa.UUID(), nullable=True),
        sa.Column("provider_name", sa.String(120), nullable=True),
        sa.Column("model_identifier", sa.String(200), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("id", name="pk_report_messages"),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["task_runs.id"],
            name="fk_report_messages_run_id_task_runs",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name="fk_report_messages_owner_id_users",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("role IN ('user', 'assistant')", name="ck_report_messages_role"),
        sa.CheckConstraint(
            "char_length(content_markdown) BETWEEN 1 AND 20000",
            name="ck_report_messages_content_length",
        ),
    )
    op.create_index("ix_report_messages_run_created", "report_messages", ["run_id", "created_at"])
    op.create_index("ix_report_messages_owner_id", "report_messages", ["owner_id"])
    op.execute(GUARD_FN)
    op.execute(
        "CREATE TRIGGER report_messages_guard BEFORE INSERT ON report_messages "
        "FOR EACH ROW EXECUTE FUNCTION report_messages_guard()"
    )
    # pare_reject_update() comes from 0009.
    op.execute(
        "CREATE TRIGGER report_messages_immutable BEFORE UPDATE ON report_messages "
        "FOR EACH ROW EXECUTE FUNCTION pare_reject_update()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS report_messages_immutable ON report_messages")
    op.execute("DROP TRIGGER IF EXISTS report_messages_guard ON report_messages")
    op.execute("DROP FUNCTION IF EXISTS report_messages_guard()")
    op.drop_index("ix_report_messages_owner_id", table_name="report_messages")
    op.drop_index("ix_report_messages_run_created", table_name="report_messages")
    op.drop_table("report_messages")
