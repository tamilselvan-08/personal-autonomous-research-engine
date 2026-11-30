"""Plan status changes, supersession and review-history events (shared by the planner and
the review service). Functions add to the current transaction; callers commit.

Review history is stored in ``audit_events`` (entity_type ``research_plan``, entity_id =
plan id): the existing append-only audit log already has the actor, action, details and
timestamp a review event needs, so no separate events table is created.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.domain import plan_lifecycle
from app.models import PlanApproval, ResearchPlan, ResearchTask, TaskStatus
from app.models.enums import ApprovalStatus, PlanStatus
from app.services import audit_service, task_service

PLAN_ENTITY = "research_plan"


def record_event(
    db: Session,
    *,
    actor_id: uuid.UUID | None,
    action: str,
    plan: ResearchPlan,
    details: dict[str, Any] | None = None,
) -> None:
    audit_service.record(
        db,
        actor_id=actor_id,
        action=action,
        entity_type=PLAN_ENTITY,
        entity_id=plan.id,
        data={"task_id": str(plan.task_id), "version": plan.version, **(details or {})},
    )


def set_status(
    db: Session,
    plan: ResearchPlan,
    target: PlanStatus,
    *,
    actor_id: uuid.UUID | None,
    action: str,
    details: dict[str, Any] | None = None,
) -> None:
    """Move a plan version through the lifecycle and record the event."""
    current = PlanStatus(plan.status)
    plan_lifecycle.assert_transition(current, target)
    plan.status = target.value
    plan.status_changed_at = datetime.now(UTC)
    record_event(
        db,
        actor_id=actor_id,
        action=action,
        plan=plan,
        details={"from": current.value, "to": target.value, **(details or {})},
    )


def supersede_previous(
    db: Session, task: ResearchTask, new_plan: ResearchPlan, *, actor_id: uuid.UUID | None
) -> None:
    """A newer version exists: earlier versions become superseded. If one was approved, its
    approval is superseded too (never inherited) and the task goes back to awaiting approval.
    """
    earlier = db.scalars(
        select(ResearchPlan)
        .where(ResearchPlan.task_id == task.id, ResearchPlan.version < new_plan.version)
        .order_by(ResearchPlan.version)
    )
    now = datetime.now(UTC)
    for plan in earlier:
        if not plan_lifecycle.can_transition(PlanStatus(plan.status), PlanStatus.SUPERSEDED):
            continue
        set_status(
            db,
            plan,
            PlanStatus.SUPERSEDED,
            actor_id=actor_id,
            action="plan.superseded",
            details={"by_version": new_plan.version},
        )
    superseded_approvals = db.execute(
        update(PlanApproval)
        .where(
            PlanApproval.task_id == task.id,
            PlanApproval.status == ApprovalStatus.ACTIVE.value,
        )
        .values(status=ApprovalStatus.SUPERSEDED.value, superseded_at=now)
        .returning(PlanApproval.id)
    ).all()
    if superseded_approvals and task.status is TaskStatus.APPROVED:
        task_service.transition(
            db,
            task,
            TaskStatus.AWAITING_APPROVAL,
            actor_id=actor_id,
            reason=f"plan version {new_plan.version} replaced the approved version",
        )
