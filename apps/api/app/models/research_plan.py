"""Generated research plans: immutable, versioned per research task (PRD §14.2)."""

import uuid
from datetime import datetime
from typing import Any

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
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.ai import check_in
from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import ApprovalStatus, PlanSource, PlanStatus


class ResearchPlan(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One version of a task's plan.

    ``content`` and ``content_hash`` are written once; a database trigger rejects any later
    change to them (or to ``version`` / ``task_id``). Regenerating creates a new row.
    """

    __tablename__ = "research_plans"
    __table_args__ = (
        UniqueConstraint("task_id", "version", name="uq_research_plans_task_version"),
        CheckConstraint("version >= 1", name="version"),
        CheckConstraint(check_in("status", PlanStatus), name="status"),
        CheckConstraint(check_in("source", PlanSource), name="source"),
        CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="content_hash"),
        CheckConstraint("jsonb_typeof(content) = 'object'", name="content"),
        Index("ix_research_plans_owner_task", "owner_id", "task_id"),
    )

    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("research_tasks.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("research_plans.id", ondelete="SET NULL"), nullable=True
    )
    schema_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    # The validated plan (ResearchPlanContent) and SHA-256 of its canonical JSON.
    content: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # What the plan was generated from, kept separately from the (editable) task.
    input_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Validation warnings and the defaults code applied (never hidden from the user).
    validation: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    # Who produced it: snapshots survive provider/model deletion.
    planner_provider: Mapped[str] = mapped_column(String(100), nullable=False)
    planner_model: Mapped[str] = mapped_column(String(200), nullable=False)
    planner_model_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_models.id", ondelete="SET NULL"), nullable=True
    )
    routing_role: Mapped[str] = mapped_column(String(32), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    # Measured for this generation (all attempts): tokens, cost estimate, latency, attempts.
    generation: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PlanApproval(UUIDPrimaryKeyMixin, Base):
    """A user's approval of one exact plan version (PRD §14.2 plan_approvals).

    Never deleted or rewritten: revocation and supersession only set the status and
    timestamps. A trigger checks on insert that ``plan_version`` and ``content_hash`` match
    the plan, and rejects later changes to the approval's identity. At most one active
    approval per task (partial unique index).
    """

    __tablename__ = "plan_approvals"
    __table_args__ = (
        CheckConstraint(check_in("status", ApprovalStatus), name="status"),
        CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="content_hash"),
        CheckConstraint(
            "(status = 'revoked') = (revoked_at IS NOT NULL)", name="revoked_consistent"
        ),
        CheckConstraint(
            "(status = 'superseded') = (superseded_at IS NOT NULL)",
            name="superseded_consistent",
        ),
        Index("ix_plan_approvals_owner_task", "owner_id", "task_id"),
        Index("ix_plan_approvals_plan", "plan_id"),
        Index(
            "uq_plan_approvals_one_active_per_task",
            "task_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("research_plans.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("research_tasks.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    plan_version: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Limits as approved (PRD FR-APR-001): what a future run must stay within.
    limits_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    revocation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
