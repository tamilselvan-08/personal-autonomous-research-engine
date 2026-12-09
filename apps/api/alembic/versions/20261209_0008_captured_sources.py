"""Captured sources (with per-run citation ids [S1], [S2], ...) and per-domain rate limits.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of the enum values for this migration.
SOURCE_STATUSES = ("captured", "blocked", "robots_disallowed", "unsafe_url", "skipped", "failed")
FETCH_METHODS = ("browser", "http")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


# A citation must always point to the same text: what was fetched, and the [Sn] it got,
# can never be rewritten.
IMMUTABLE_FN = """
CREATE OR REPLACE FUNCTION captured_sources_immutable() RETURNS trigger AS $$
BEGIN
    IF NEW.run_id IS DISTINCT FROM OLD.run_id
       OR NEW.task_id IS DISTINCT FROM OLD.task_id
       OR NEW.owner_id IS DISTINCT FROM OLD.owner_id
       OR NEW.url IS DISTINCT FROM OLD.url
       OR NEW.final_url IS DISTINCT FROM OLD.final_url
       OR NEW.fetched_at IS DISTINCT FROM OLD.fetched_at
       OR NEW.status IS DISTINCT FROM OLD.status
       OR NEW.citation_number IS DISTINCT FROM OLD.citation_number
       OR NEW.content_hash IS DISTINCT FROM OLD.content_hash
       OR NEW.extracted_text IS DISTINCT FROM OLD.extracted_text THEN
        RAISE EXCEPTION 'captured sources are immutable (source %)', OLD.id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.create_table(
        "captured_sources",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("task_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("citation_number", sa.Integer(), nullable=True),
        sa.Column("url", sa.String(2000), nullable=False),
        sa.Column("final_url", sa.String(2000), nullable=True),
        sa.Column(
            "fetched_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("method", sa.String(16), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("reason", sa.String(120), nullable=True),
        sa.Column("http_status", sa.SmallInteger(), nullable=True),
        sa.Column("content_type", sa.String(120), nullable=True),
        sa.Column("title", sa.String(300), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column("extracted_text", sa.Text(), nullable=True),
        sa.Column("text_chars", sa.Integer(), nullable=True),
        sa.Column("search_query", sa.String(300), nullable=True),
        sa.Column("search_rank", sa.SmallInteger(), nullable=True),
        sa.Column("search_engine", sa.String(50), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_captured_sources"),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["task_runs.id"],
            name="fk_captured_sources_run_id_task_runs",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["research_tasks.id"],
            name="fk_captured_sources_task_id_research_tasks",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name="fk_captured_sources_owner_id_users",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("run_id", "url", name="uq_captured_sources_run_url"),
        sa.UniqueConstraint("run_id", "citation_number", name="uq_captured_sources_run_citation"),
        sa.CheckConstraint(_in("status", SOURCE_STATUSES), name="ck_captured_sources_status"),
        sa.CheckConstraint(_in("method", FETCH_METHODS), name="ck_captured_sources_method"),
        sa.CheckConstraint(
            "citation_number IS NULL OR citation_number >= 1",
            name="ck_captured_sources_citation_number",
        ),
        sa.CheckConstraint(
            "content_hash IS NULL OR content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_captured_sources_content_hash",
        ),
        sa.CheckConstraint(
            "(status = 'captured') = (citation_number IS NOT NULL)",
            name="ck_captured_sources_citation_only_when_captured",
        ),
        sa.CheckConstraint(
            "(status = 'captured') = (extracted_text IS NOT NULL) "
            "AND (extracted_text IS NULL) = (content_hash IS NULL)",
            name="ck_captured_sources_text_only_when_captured",
        ),
        sa.CheckConstraint(
            "status = 'captured' OR reason IS NOT NULL",
            name="ck_captured_sources_reason_required",
        ),
    )
    op.create_index("ix_captured_sources_owner_task", "captured_sources", ["owner_id", "task_id"])
    op.execute(IMMUTABLE_FN)
    op.execute(
        "CREATE TRIGGER captured_sources_immutable BEFORE UPDATE ON captured_sources "
        "FOR EACH ROW EXECUTE FUNCTION captured_sources_immutable()"
    )

    op.create_table(
        "domain_rate_limits",
        sa.Column("domain", sa.String(255), nullable=False),
        sa.Column("next_allowed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("domain", name="pk_domain_rate_limits"),
    )


def downgrade() -> None:
    op.drop_table("domain_rate_limits")
    op.execute("DROP TRIGGER IF EXISTS captured_sources_immutable ON captured_sources")
    op.execute("DROP FUNCTION IF EXISTS captured_sources_immutable()")
    op.drop_index("ix_captured_sources_owner_task", table_name="captured_sources")
    op.drop_table("captured_sources")
