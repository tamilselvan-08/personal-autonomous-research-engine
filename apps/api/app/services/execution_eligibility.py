"""Execution eligibility: may this task be executed by a future research phase?

Reusable by later execution modules (search, crawling, Temporal workflows). It only
*checks*; nothing here starts, queues or schedules anything. Every reason it refuses is
returned, so the UI and logs can say exactly why.

A task is eligible only if all of these hold:

1. The task exists and belongs to the user.
2. The task is in ``approved`` status.
3. It has an active (not revoked, not superseded) approval.
4. The approval names the plan's exact version.
5. The stored plan hash equals the approved hash, and re-hashing the stored content
   gives the same value (the content was not altered after approval).
6. The plan version is ``approved`` and is still the latest version (not superseded).
7. The plan passes the structural validation rules.
"""

import uuid
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.domain.research_plan import content_hash, structural_problems
from app.models import PlanApproval, ResearchPlan, ResearchTask, TaskStatus
from app.models.enums import ApprovalStatus, PlanStatus
from app.repositories import plan_repository
from app.schemas.plan import EligibilityOut, EligibilityReason, ResearchPlanContent


def _reason(code: str, message: str) -> EligibilityReason:
    return EligibilityReason(code=code, message=message)


def check_execution_eligibility(
    db: Session, settings: Settings, owner_id: uuid.UUID, task_id: uuid.UUID
) -> EligibilityOut:
    from app.services.planner_service import limit_policy  # avoid an import cycle

    reasons: list[EligibilityReason] = []
    result = {
        "task_id": task_id,
        "plan_id": None,
        "plan_version": None,
        "approval_id": None,
        "content_hash": None,
    }
    now = datetime.now(UTC)

    task = db.scalar(
        select(ResearchTask).where(ResearchTask.id == task_id, ResearchTask.owner_id == owner_id)
    )
    if task is None:
        # Same answer for "missing" and "someone else's": existence is not revealed.
        return EligibilityOut(
            **result,
            eligible=False,
            reasons=[_reason("TASK_NOT_FOUND", "Research task not found.")],
            checked_at=now,
        )
    if task.status is not TaskStatus.APPROVED:
        reasons.append(
            _reason(
                "TASK_NOT_APPROVED",
                f"The task is {task.status.value.replace('_', ' ')}, not approved.",
            )
        )

    approval = db.scalar(
        select(PlanApproval).where(
            PlanApproval.task_id == task.id,
            PlanApproval.owner_id == owner_id,
            PlanApproval.status == ApprovalStatus.ACTIVE.value,
        )
    )
    if approval is None:
        last = db.scalar(
            select(PlanApproval)
            .where(PlanApproval.task_id == task.id, PlanApproval.owner_id == owner_id)
            .order_by(PlanApproval.approved_at.desc())
            .limit(1)
        )
        if last is not None and last.status == ApprovalStatus.REVOKED.value:
            reasons.append(_reason("APPROVAL_REVOKED", "The plan's approval was revoked."))
        elif last is not None and last.status == ApprovalStatus.SUPERSEDED.value:
            reasons.append(
                _reason(
                    "APPROVAL_SUPERSEDED",
                    "A newer plan version replaced the approved one; approve the new version.",
                )
            )
        else:
            reasons.append(_reason("NO_APPROVED_PLAN", "No plan version has been approved."))
        return EligibilityOut(**result, eligible=False, reasons=reasons, checked_at=now)

    result.update(approval_id=approval.id, content_hash=approval.content_hash)
    plan = db.scalar(
        select(ResearchPlan).where(
            ResearchPlan.id == approval.plan_id, ResearchPlan.owner_id == owner_id
        )
    )
    if plan is None:
        reasons.append(_reason("PLAN_MISSING", "The approved plan version no longer exists."))
        return EligibilityOut(**result, eligible=False, reasons=reasons, checked_at=now)
    result.update(plan_id=plan.id, plan_version=plan.version)

    if plan.version != approval.plan_version:
        reasons.append(
            _reason("VERSION_MISMATCH", "The approval does not reference this plan version.")
        )
    if plan.content_hash != approval.content_hash:
        reasons.append(
            _reason("HASH_MISMATCH", "The plan's content hash differs from the approved hash.")
        )
    try:
        content = ResearchPlanContent.model_validate(plan.content)
    except ValidationError:
        reasons.append(_reason("PLAN_INVALID", "The stored plan no longer passes validation."))
        content = None
    if content is not None:
        if content_hash(content) != approval.content_hash:
            reasons.append(
                _reason(
                    "CONTENT_ALTERED",
                    "Re-hashing the stored plan does not match the approved hash.",
                )
            )
        if problems := structural_problems(content, limit_policy(settings), check_urls=False):
            reasons.append(
                _reason("PLAN_INVALID", "The plan fails validation: " + "; ".join(problems[:5]))
            )
    if plan.status != PlanStatus.APPROVED.value:
        reasons.append(
            _reason("PLAN_NOT_APPROVED", f"The plan version is {plan.status.replace('_', ' ')}.")
        )
    if plan_repository.latest_version(db, task.id) != plan.version:
        reasons.append(
            _reason("PLAN_SUPERSEDED", "A newer plan version exists; the approval is out of date.")
        )
    return EligibilityOut(**result, eligible=not reasons, reasons=reasons, checked_at=now)
