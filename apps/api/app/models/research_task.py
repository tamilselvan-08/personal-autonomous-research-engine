import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import TaskStatus
from app.models.project import Project

task_status_enum = Enum(
    TaskStatus,
    name="research_task_status_enum",
    values_callable=lambda e: [m.value for m in e],
    validate_strings=True,
)


class ResearchTask(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "research_tasks"
    __table_args__ = (
        Index("ix_research_tasks_owner_status", "owner_id", "status"),
        Index("ix_research_tasks_owner_updated", "owner_id", "updated_at"),
        CheckConstraint("jsonb_typeof(hints) = 'object'", name="hints"),
        CheckConstraint(
            "schedule_interval_minutes IS NULL OR schedule_interval_minutes >= 15",
            name="schedule_interval",
        ),
        CheckConstraint(
            "(schedule_interval_minutes IS NULL) = (next_run_at IS NULL)",
            name="schedule_consistent",
        ),
        CheckConstraint("max_runs IS NULL OR max_runs >= 1", name="max_runs"),
        CheckConstraint("runs_completed >= 0", name="runs_completed"),
        CheckConstraint(
            "schedule_paused_at IS NULL OR schedule_interval_minutes IS NOT NULL",
            name="schedule_paused",
        ),
        Index(
            "ix_research_tasks_next_run_at",
            "next_run_at",
            postgresql_where=text("next_run_at IS NOT NULL"),
        ),
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    objective: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[TaskStatus] = mapped_column(
        task_status_enum, nullable=False, server_default=TaskStatus.DRAFT.value
    )
    # Planning hints (PRD §8.2): target count, required fields, constraints, hard limits.
    # Validated by app.schemas.task.TaskHints; {} when none were given.
    hints: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Recurring schedule (migrations 0007, 0010), run by the worker's sweep
    # (app.services.schedule_service). runs_completed counts scheduled runs that ended
    # (completed or failed); the schedule stops when it reaches max_runs.
    schedule_interval_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    max_runs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    runs_completed: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # Set while the user has paused the schedule (migration 0013); the sweep skips it.
    schedule_paused_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    project: Mapped[Project | None] = relationship(lazy="joined")
