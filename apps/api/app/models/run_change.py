"""What changed since the previous completed run of the same task (migration 0014).

One row per completed run that has an earlier completed run. ``diff`` is PARE's deterministic
comparison; ``summary_markdown`` is the optional AI summary of it, which passed the change
guard before insert. A trigger re-checks the owner, the task, and every ``[Sn]``/``[Pn]`` id;
rows are append-only.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class RunChange(Base):
    __tablename__ = "run_changes"
    __table_args__ = (Index("ix_run_changes_owner_id", "owner_id"),)

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("task_runs.id", ondelete="CASCADE"), primary_key=True
    )
    previous_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("task_runs.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    diff: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    summary_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    call_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    provider_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    model_identifier: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
