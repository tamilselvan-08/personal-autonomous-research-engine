"""Extraction results and reports (migration 0009).

- ``SourceExtraction``: one row per captured source the extractor processed in a run. Its
  presence makes the extract step idempotent (a source is never sent to the AI twice).
- ``ExtractedClaim``: every value the extractor proposed, with the quote it gave and whether
  code found that quote verbatim in the source (``supported``) or not (``unsupported``).
- ``Report``: a report that passed the Citation Guard. Rejected drafts are never stored. A
  database trigger re-checks citations and links on insert.
All three are immutable (triggers).
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.ai import check_in
from app.models.base import Base, UUIDPrimaryKeyMixin
from app.models.enums import ClaimStatus, ExtractionStatus


class _RunOwned:
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("task_runs.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("research_tasks.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SourceExtraction(UUIDPrimaryKeyMixin, _RunOwned, Base):
    __tablename__ = "source_extractions"
    __table_args__ = (
        UniqueConstraint("run_id", "source_id", name="uq_source_extractions_run_source"),
        CheckConstraint(check_in("status", ExtractionStatus), name="status"),
        CheckConstraint("(status = 'failed') = (error_code IS NOT NULL)", name="error_when_failed"),
        CheckConstraint("supported_count >= 0 AND supported_count <= claim_count", name="counts"),
    )

    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("captured_sources.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    claim_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    supported_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    prompt_version: Mapped[str] = mapped_column(String(40), nullable=False)
    call_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    provider_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    model_identifier: Mapped[str | None] = mapped_column(String(200), nullable=True)
    est_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)


class ExtractedClaim(UUIDPrimaryKeyMixin, _RunOwned, Base):
    __tablename__ = "extracted_claims"
    __table_args__ = (
        CheckConstraint(check_in("status", ClaimStatus), name="status"),
        CheckConstraint("(status = 'supported') = (reason IS NULL)", name="reason"),
        CheckConstraint("citation_number >= 1", name="citation_number"),
        Index("ix_extracted_claims_run_status", "run_id", "status"),
    )

    extraction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("source_extractions.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("captured_sources.id", ondelete="CASCADE"), nullable=False
    )
    citation_number: Mapped[int] = mapped_column(Integer, nullable=False)
    entity_name: Mapped[str] = mapped_column(String(200), nullable=False)
    field_name: Mapped[str] = mapped_column(String(80), nullable=False)
    value: Mapped[str] = mapped_column(String(300), nullable=False)
    quote: Mapped[str] = mapped_column(String(600), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(40), nullable=True)


class Report(UUIDPrimaryKeyMixin, _RunOwned, Base):
    __tablename__ = "reports"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_reports_run_id"),
        CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="content_hash"),
        Index("ix_reports_owner_task", "owner_id", "task_id"),
    )

    title: Mapped[str] = mapped_column(String(300), nullable=False)
    content_markdown: Mapped[str] = mapped_column(Text, nullable=False)
    cited_numbers: Mapped[list[int]] = mapped_column(ARRAY(Integer), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(40), nullable=False)
    call_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    provider_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    model_identifier: Mapped[str | None] = mapped_column(String(200), nullable=True)
    est_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
