"""Sources a run tried to read (migration 0008).

Every URL a run attempts gets one row, whatever happened (captured, blocked, disallowed by
robots.txt, refused by the SSRF guard, skipped, failed). Only captured pages get a citation
number: ``[S1]``, ``[S2]``, … in capture order within the run, which reports cite. A trigger
makes rows immutable, so a citation always points to the same text.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.ai import check_in
from app.models.base import Base, UUIDPrimaryKeyMixin
from app.models.enums import FetchMethod, SourceStatus


class CapturedSource(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "captured_sources"
    __table_args__ = (
        UniqueConstraint("run_id", "url", name="uq_captured_sources_run_url"),
        UniqueConstraint("run_id", "citation_number", name="uq_captured_sources_run_citation"),
        CheckConstraint(check_in("status", SourceStatus), name="status"),
        CheckConstraint(check_in("method", FetchMethod), name="method"),
        CheckConstraint("citation_number IS NULL OR citation_number >= 1", name="citation_number"),
        CheckConstraint(
            "content_hash IS NULL OR content_hash ~ '^[0-9a-f]{64}$'", name="content_hash"
        ),
        CheckConstraint(
            "(status = 'captured') = (citation_number IS NOT NULL)",
            name="citation_only_when_captured",
        ),
        CheckConstraint(
            "(status = 'captured') = (extracted_text IS NOT NULL) "
            "AND (extracted_text IS NULL) = (content_hash IS NULL)",
            name="text_only_when_captured",
        ),
        CheckConstraint("status = 'captured' OR reason IS NOT NULL", name="reason_required"),
        Index("ix_captured_sources_owner_task", "owner_id", "task_id"),
        # Recent-source stats on the Browser Manager page (migration 0011).
        Index("ix_captured_sources_owner_fetched_at", "owner_id", "fetched_at"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("task_runs.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("research_tasks.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    citation_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    url: Mapped[str] = mapped_column(String(2000), nullable=False)
    final_url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    http_status: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    extracted_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    text_chars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    search_query: Mapped[str | None] = mapped_column(String(300), nullable=True)
    search_rank: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    search_engine: Mapped[str | None] = mapped_column(String(50), nullable=True)

    @property
    def citation_id(self) -> str | None:
        return f"S{self.citation_number}" if self.citation_number is not None else None


class DomainRateLimit(Base):
    """Earliest time the next request to a registrable domain may be sent (all workers)."""

    __tablename__ = "domain_rate_limits"

    domain: Mapped[str] = mapped_column(String(255), primary_key=True)
    next_allowed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
