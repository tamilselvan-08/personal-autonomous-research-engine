"""Follow-up questions and answers about a completed report (migration 0012).

One row per turn: the user's question (``role = user``) or PARE's answer (``assistant``).
Answers passed the Citation Guard before insert; a trigger re-checks their citations and links
against the run's captured sources and that ``owner_id`` owns the run. Rows are append-only.
"""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPrimaryKeyMixin

ROLE_USER = "user"
ROLE_ASSISTANT = "assistant"


class ReportMessage(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "report_messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="role"),
        CheckConstraint("char_length(content_markdown) BETWEEN 1 AND 20000", name="content_length"),
        Index("ix_report_messages_run_created", "run_id", "created_at"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("task_runs.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content_markdown: Mapped[str] = mapped_column(Text, nullable=False)
    cited_numbers: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), nullable=False, server_default="{}"
    )
    prompt_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    call_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    provider_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    model_identifier: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
