"""Extraction results (source_extractions, extracted_claims) and guarded reports.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of the enum values for this migration.
EXTRACTION_STATUSES = ("done", "failed")
CLAIM_STATUSES = ("supported", "unsupported")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


IMMUTABLE_FN = """
CREATE OR REPLACE FUNCTION pare_reject_update() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% rows are immutable (row %)', TG_TABLE_NAME, OLD.id
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$ LANGUAGE plpgsql;
"""

# Database backstop for the Citation Guard (app/domain/citation_guard.py does the full,
# stricter check first). Every [Sn] must be a captured source of the report's run, and every
# http(s) URL in the report must equal a captured url or final_url of that run.
# URL extraction stops before whitespace, <>()[]"'` and trims trailing sentence punctuation,
# so "[Title](https://x.org/a)." yields https://x.org/a. PARE writes "(" and ")" inside URLs
# as %28 / %29; they are decoded before comparing.
GUARD_FN = r"""
CREATE OR REPLACE FUNCTION reports_citation_guard() RETURNS trigger AS $$
DECLARE
    n text;
    u text;
BEGIN
    FOR n IN SELECT (regexp_matches(NEW.content_markdown, '\[S([0-9]+)\]', 'g'))[1] LOOP
        IF NOT EXISTS (
            SELECT 1 FROM captured_sources
            WHERE run_id = NEW.run_id AND status = 'captured'
              AND citation_number = n::int
        ) THEN
            RAISE EXCEPTION 'report cites [S%] which is not a captured source of run %',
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
            RAISE EXCEPTION 'report links % which is not a captured source of run %',
                u, NEW.run_id USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def _owner_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("task_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
    ]


def _owner_fks(table: str) -> list[sa.ForeignKeyConstraint]:
    return [
        sa.ForeignKeyConstraint(
            ["run_id"], ["task_runs.id"], name=f"fk_{table}_run_id_task_runs", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["research_tasks.id"],
            name=f"fk_{table}_task_id_research_tasks",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=f"fk_{table}_owner_id_users", ondelete="CASCADE"
        ),
    ]


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "source_extractions",
        *_owner_columns(),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error_code", sa.String(80), nullable=True),
        sa.Column("claim_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("supported_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("truncated", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("prompt_version", sa.String(40), nullable=False),
        sa.Column("call_id", sa.UUID(), nullable=True),
        sa.Column("provider_name", sa.String(120), nullable=True),
        sa.Column("model_identifier", sa.String(200), nullable=True),
        sa.Column("est_cost_usd", sa.Numeric(12, 6), nullable=True),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_source_extractions"),
        *_owner_fks("source_extractions"),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["captured_sources.id"],
            name="fk_source_extractions_source_id_captured_sources",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("run_id", "source_id", name="uq_source_extractions_run_source"),
        sa.CheckConstraint(_in("status", EXTRACTION_STATUSES), name="ck_source_extractions_status"),
        sa.CheckConstraint(
            "(status = 'failed') = (error_code IS NOT NULL)",
            name="ck_source_extractions_error_when_failed",
        ),
        sa.CheckConstraint(
            "supported_count >= 0 AND supported_count <= claim_count",
            name="ck_source_extractions_counts",
        ),
    )

    op.create_table(
        "extracted_claims",
        *_owner_columns(),
        sa.Column("extraction_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("citation_number", sa.Integer(), nullable=False),
        sa.Column("entity_name", sa.String(200), nullable=False),
        sa.Column("field_name", sa.String(80), nullable=False),
        sa.Column("value", sa.String(300), nullable=False),
        sa.Column("quote", sa.String(600), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(40), nullable=True),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_extracted_claims"),
        *_owner_fks("extracted_claims"),
        sa.ForeignKeyConstraint(
            ["extraction_id"],
            ["source_extractions.id"],
            name="fk_extracted_claims_extraction_id_source_extractions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["captured_sources.id"],
            name="fk_extracted_claims_source_id_captured_sources",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(_in("status", CLAIM_STATUSES), name="ck_extracted_claims_status"),
        sa.CheckConstraint(
            "(status = 'supported') = (reason IS NULL)", name="ck_extracted_claims_reason"
        ),
        sa.CheckConstraint("citation_number >= 1", name="ck_extracted_claims_citation_number"),
    )
    op.create_index("ix_extracted_claims_run_status", "extracted_claims", ["run_id", "status"])

    op.create_table(
        "reports",
        *_owner_columns(),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("content_markdown", sa.Text(), nullable=False),
        sa.Column("cited_numbers", postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("prompt_version", sa.String(40), nullable=False),
        sa.Column("call_id", sa.UUID(), nullable=True),
        sa.Column("provider_name", sa.String(120), nullable=True),
        sa.Column("model_identifier", sa.String(200), nullable=True),
        sa.Column("est_cost_usd", sa.Numeric(12, 6), nullable=True),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_reports"),
        *_owner_fks("reports"),
        sa.UniqueConstraint("run_id", name="uq_reports_run_id"),
        sa.CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="ck_reports_content_hash"),
    )
    op.create_index("ix_reports_owner_task", "reports", ["owner_id", "task_id"])

    op.execute(IMMUTABLE_FN)
    op.execute(GUARD_FN)
    for table in ("source_extractions", "extracted_claims", "reports"):
        op.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION pare_reject_update()"
        )
    op.execute(
        "CREATE TRIGGER reports_citation_guard BEFORE INSERT ON reports "
        "FOR EACH ROW EXECUTE FUNCTION reports_citation_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS reports_citation_guard ON reports")
    for table in ("reports", "extracted_claims", "source_extractions"):
        op.execute(f"DROP TRIGGER IF EXISTS {table}_immutable ON {table}")
    op.drop_index("ix_reports_owner_task", table_name="reports")
    op.drop_table("reports")
    op.drop_index("ix_extracted_claims_run_status", table_name="extracted_claims")
    op.drop_table("extracted_claims")
    op.drop_table("source_extractions")
    op.execute("DROP FUNCTION IF EXISTS reports_citation_guard()")
    op.execute("DROP FUNCTION IF EXISTS pare_reject_update()")
