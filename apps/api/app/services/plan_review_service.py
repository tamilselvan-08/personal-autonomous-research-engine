"""Plan review, editing, comparison, approval and revocation (Phase 4).

Every state-changing operation:

* locks the task row (``SELECT … FOR UPDATE``) so concurrent requests are serialised;
* checks what the client saw (status, version, content hash) against the database and
  answers 409 if it is stale — the frontend's view of the plan is never trusted;
* runs in one transaction (all or nothing) and records a review event.

Approval is bound to one exact version and hash, can only be given by the authenticated
owner through an explicit request with ``confirm: true``, and is never inherited by a newer
version. Nothing here starts research; execution eligibility is only *checked*
(``execution_eligibility``).
"""

import uuid
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.domain import plan_lifecycle
from app.domain.plan_diff import PlanDiff, diff_plans
from app.domain.plan_lifecycle import ACTION_TARGET, ReviewAction
from app.domain.research_plan import (
    PlanValidationError,
    TaskContext,
    consistency_problems,
    content_hash,
    finalise_edit,
    structural_problems,
)
from app.models import AuditEvent, PlanApproval, ResearchPlan, ResearchTask, TaskStatus, User
from app.models.enums import ApprovalStatus, PlanSource, PlanStatus
from app.repositories import plan_repository
from app.schemas.plan import (
    SCHEMA_VERSION,
    ApprovalOut,
    ApproveIn,
    PlanReviewOut,
    PlanSaveIn,
    PlanVersionOut,
    ResearchPlanContent,
    ResearchPlanOut,
    ReviewDecisionIn,
    ReviewEventOut,
    RevokeIn,
)
from app.schemas.task import TaskHints
from app.services import plan_lifecycle_service, task_service
from app.services.execution_eligibility import check_execution_eligibility
from app.services.plan_lifecycle_service import PLAN_ENTITY, record_event, set_status
from app.services.planner_service import _extractor_prices, limit_policy, to_out

PLAN_NOT_FOUND = "Research plan not found."


# --- helpers ------------------------------------------------------------------------------


def _plan(db: Session, owner_id: uuid.UUID, plan_id: uuid.UUID) -> ResearchPlan:
    plan = plan_repository.get(db, owner_id, plan_id)
    if plan is None:
        raise NotFoundError(PLAN_NOT_FOUND, code="PLAN_NOT_FOUND")
    return plan


def _lock_task(db: Session, owner_id: uuid.UUID, task_id: uuid.UUID) -> ResearchTask:
    task = db.scalar(
        select(ResearchTask)
        .where(ResearchTask.id == task_id, ResearchTask.owner_id == owner_id)
        .with_for_update(of=ResearchTask)
    )
    if task is None:
        db.rollback()
        raise NotFoundError("Research task not found.")
    return task


def _fail(db: Session, error: AppError) -> AppError:
    db.rollback()
    return error


def _require_reviewable(db: Session, task: ResearchTask) -> None:
    if task.status not in plan_lifecycle.REVIEWABLE_TASK_STATUSES:
        raise _fail(
            db,
            ConflictError(
                f"Plans can't be reviewed while the task is {task.status.value.replace('_', ' ')}."
                + (
                    " Generate a new plan for the edited task."
                    if task.status is TaskStatus.DRAFT
                    else ""
                ),
                code="TASK_NOT_REVIEWABLE",
                details={"task_status": task.status.value},
            ),
        )


def _require_latest(db: Session, plan: ResearchPlan) -> None:
    latest = plan_repository.latest_version(db, plan.task_id)
    if plan.version != latest:
        raise _fail(
            db,
            ConflictError(
                f"Version {plan.version} is not the latest (version {latest} is). Open the "
                "latest version and try again.",
                code="PLAN_VERSION_STALE",
                details={"latest_version": latest, "plan_version": plan.version},
            ),
        )


def _content(plan: ResearchPlan) -> ResearchPlanContent:
    return ResearchPlanContent.model_validate(plan.content)


def _names(db: Session, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    real = {i for i in ids if i is not None}
    if not real:
        return {}
    return {u.id: u.display_name for u in db.scalars(select(User).where(User.id.in_(real)))}


def _approval_out(a: PlanApproval, names: dict[uuid.UUID, str]) -> ApprovalOut:
    return ApprovalOut(
        id=a.id,
        plan_id=a.plan_id,
        task_id=a.task_id,
        plan_version=a.plan_version,
        content_hash=a.content_hash,
        status=ApprovalStatus(a.status),
        approved_by=a.approved_by,
        approved_by_name=names.get(a.approved_by) if a.approved_by else None,
        approved_at=a.approved_at,
        limits_snapshot=a.limits_snapshot,
        revoked_at=a.revoked_at,
        revoked_by=a.revoked_by,
        revoked_by_name=names.get(a.revoked_by) if a.revoked_by else None,
        revocation_reason=a.revocation_reason,
        superseded_at=a.superseded_at,
    )


def _active_approval(db: Session, task_id: uuid.UUID) -> PlanApproval | None:
    return db.scalar(
        select(PlanApproval).where(
            PlanApproval.task_id == task_id, PlanApproval.status == ApprovalStatus.ACTIVE.value
        )
    )


# --- reading ------------------------------------------------------------------------------


def get_review(
    db: Session, settings: Settings, owner_id: uuid.UUID, plan_id: uuid.UUID
) -> PlanReviewOut:
    """Everything the review page needs. Read-only: viewing never changes any state."""
    plan = _plan(db, owner_id, plan_id)
    task = db.get(ResearchTask, plan.task_id)
    if task is None:  # pragma: no cover - plans cascade with their task
        raise NotFoundError(PLAN_NOT_FOUND, code="PLAN_NOT_FOUND")
    latest = plan_repository.latest_version(db, plan.task_id)
    active = _active_approval(db, task.id)
    names = _names(db, {active.approved_by, active.revoked_by} if active else set())
    actions = plan_lifecycle.allowed_actions(
        PlanStatus(plan.status), is_latest=plan.version == latest, task_status=task.status
    )
    return PlanReviewOut(
        plan=to_out(plan, is_latest=plan.version == latest),
        status_changed_at=plan.status_changed_at,
        updated_at=plan.updated_at,
        task_title=task.title,
        task_objective=task.objective,
        task_status=task.status.value,
        task_hints=TaskHints.model_validate(task.hints or {}).model_dump(),
        latest_version=latest,
        allowed_actions=[a.value for a in actions],
        active_approval=_approval_out(active, names) if active else None,
        eligibility=check_execution_eligibility(db, settings, owner_id, task.id),
    )


def list_versions(db: Session, owner_id: uuid.UUID, plan_id: uuid.UUID) -> list[PlanVersionOut]:
    plan = _plan(db, owner_id, plan_id)
    plans = plan_repository.list_for_task(db, owner_id, plan.task_id)
    latest = plans[0].version if plans else 0
    active = _active_approval(db, plan.task_id)
    return [
        PlanVersionOut(
            id=p.id,
            task_id=p.task_id,
            version=p.version,
            status=PlanStatus(p.status),
            source=PlanSource(p.source),
            title=str(p.content.get("title", "")),
            content_hash=p.content_hash,
            planner_provider=p.planner_provider,
            planner_model=p.planner_model,
            routing_role=p.routing_role,
            created_at=p.created_at,
            parent_plan_id=p.parent_plan_id,
            status_changed_at=p.status_changed_at,
            is_latest=p.version == latest,
            is_approved=active is not None and active.plan_id == p.id,
        )
        for p in plans
    ]


def compare(
    db: Session, owner_id: uuid.UUID, plan_id: uuid.UUID, against_id: uuid.UUID
) -> PlanDiff:
    """Changes from ``against`` (usually older) to ``plan``."""
    plan = _plan(db, owner_id, plan_id)
    other = _plan(db, owner_id, against_id)
    if other.task_id != plan.task_id:
        raise AppError(
            "Only versions of the same research task can be compared.",
            code="PLAN_COMPARE_MISMATCH",
            status_code=422,
        )
    return diff_plans(other.content, plan.content)


def approval_history(db: Session, owner_id: uuid.UUID, plan_id: uuid.UUID) -> list[ApprovalOut]:
    plan = _plan(db, owner_id, plan_id)
    approvals = list(
        db.scalars(
            select(PlanApproval)
            .where(PlanApproval.task_id == plan.task_id, PlanApproval.owner_id == owner_id)
            .order_by(PlanApproval.approved_at.desc())
        )
    )
    names = _names(db, {a.approved_by for a in approvals} | {a.revoked_by for a in approvals})
    return [_approval_out(a, names) for a in approvals]


def review_history(db: Session, owner_id: uuid.UUID, plan_id: uuid.UUID) -> list[ReviewEventOut]:
    """Every plan event of the task (all versions), newest first."""
    plan = _plan(db, owner_id, plan_id)
    plans = plan_repository.list_for_task(db, owner_id, plan.task_id)
    versions = {p.id: p.version for p in plans}
    events = list(
        db.scalars(
            select(AuditEvent)
            .where(AuditEvent.entity_type == PLAN_ENTITY, AuditEvent.entity_id.in_(versions))
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(500)
        )
    )
    names = _names(db, {e.actor_id for e in events})
    return [
        ReviewEventOut(
            id=e.id,
            action=e.action,
            plan_id=e.entity_id,
            plan_version=versions.get(e.entity_id) if e.entity_id else None,
            actor_name=names.get(e.actor_id) if e.actor_id else None,
            details={k: v for k, v in (e.data or {}).items() if k not in ("task_id",)},
            created_at=e.created_at,
        )
        for e in events
    ]


# --- editing ------------------------------------------------------------------------------


def save_edit(
    db: Session, settings: Settings, owner_id: uuid.UUID, plan_id: uuid.UUID, data: PlanSaveIn
) -> ResearchPlanOut:
    """Save the user's edits as a new immutable version (the base version is untouched)."""
    base = _plan(db, owner_id, plan_id)
    task = _lock_task(db, owner_id, base.task_id)
    db.refresh(base)  # re-read under the task lock
    _require_reviewable(db, task)
    _require_latest(db, base)
    if base.content_hash != data.base_content_hash or base.status == PlanStatus.SUPERSEDED.value:
        raise _fail(
            db,
            ConflictError(
                "This version changed since you opened it. Reload and apply your edits again.",
                code="PLAN_VERSION_STALE",
                details={"latest_version": base.version},
            ),
        )
    hints = TaskHints.model_validate(task.hints or {})
    try:
        content, report = finalise_edit(
            data.plan,
            _content(base),
            hints,
            limit_policy(settings),
            _extractor_prices(db, owner_id),
        )
    except PlanValidationError as exc:
        raise _fail(
            db,
            AppError(
                "The edited plan has problems. Fix them and save again.",
                code="PLAN_VALIDATION_FAILED",
                status_code=422,
                details={"problems": exc.problems},
            ),
        ) from None
    new_hash = content_hash(content)
    if new_hash == base.content_hash:
        raise _fail(
            db,
            AppError(
                "Nothing changed: the edited plan is identical to this version.",
                code="PLAN_UNCHANGED",
                status_code=422,
            ),
        )
    diff = diff_plans(base.content, content.model_dump(mode="json"))
    version = plan_repository.latest_version(db, task.id) + 1
    plan = ResearchPlan(
        task_id=task.id,
        owner_id=owner_id,
        version=version,
        parent_plan_id=base.id,
        schema_version=SCHEMA_VERSION,
        # The user wrote this version while reviewing: it starts under review.
        status=PlanStatus.UNDER_REVIEW.value,
        source=PlanSource.EDITED.value,
        content=content.model_dump(mode="json"),
        content_hash=new_hash,
        input_snapshot=base.input_snapshot,
        feedback=None,
        validation={"warnings": report.warnings, "repairs": 0},
        planner_provider=base.planner_provider,
        planner_model=base.planner_model,
        planner_model_id=base.planner_model_id,
        routing_role=base.routing_role,
        prompt_version=base.prompt_version,
        generation={
            "attempts": 0,
            "latency_ms": 0,
            "input_tokens": None,
            "output_tokens": None,
            "est_cost_usd": None,
            "used_fallback": False,
        },
    )
    db.add(plan)
    try:
        db.flush()
    except IntegrityError as exc:
        raise _fail(
            db,
            ConflictError("Another version was saved at the same time.", code="PLAN_VERSION_STALE"),
        ) from exc
    plan_lifecycle_service.supersede_previous(db, task, plan, actor_id=owner_id)
    record_event(
        db,
        actor_id=owner_id,
        action="plan.edited",
        plan=plan,
        details={
            "from_version": base.version,
            "change_summary": data.change_summary,
            "content_hash": new_hash,
            "changed": {
                "data_fields": len(diff.data_fields.added)
                + len(diff.data_fields.removed)
                + len(diff.data_fields.changed),
                "research_questions": len(diff.research_questions.added)
                + len(diff.research_questions.removed)
                + len(diff.research_questions.changed),
                "subtasks": len(diff.subtasks.added)
                + len(diff.subtasks.removed)
                + len(diff.subtasks.changed),
                "limits": [c.field for c in diff.limits],
                "verification_strategy": [c.field for c in diff.verification_strategy],
            },
        },
    )
    db.commit()
    db.refresh(plan)
    return to_out(plan, is_latest=True)


# --- review decisions ---------------------------------------------------------------------


def decide(
    db: Session, owner_id: uuid.UUID, plan_id: uuid.UUID, data: ReviewDecisionIn
) -> ResearchPlanOut:
    """Start review, request changes, or reject this version."""
    plan = _plan(db, owner_id, plan_id)
    task = _lock_task(db, owner_id, plan.task_id)
    _require_reviewable(db, task)
    _require_latest(db, plan)
    db.refresh(plan)
    if plan.status != data.expected_status.value:
        raise _fail(
            db,
            ConflictError(
                f"The plan is now {plan.status.replace('_', ' ')}. Reload to see the change.",
                code="PLAN_STATE_CHANGED",
                details={"status": plan.status},
            ),
        )
    action = ReviewAction(data.action)
    target = ACTION_TARGET[action]
    if not plan_lifecycle.can_transition(PlanStatus(plan.status), target):
        raise _fail(
            db,
            ConflictError(
                str(plan_lifecycle.InvalidPlanTransition(PlanStatus(plan.status), target)),
                code="INVALID_PLAN_TRANSITION",
            ),
        )
    set_status(
        db,
        plan,
        target,
        actor_id=owner_id,
        action={
            ReviewAction.START_REVIEW: "plan.review_started",
            ReviewAction.REQUEST_CHANGES: "plan.changes_requested",
            ReviewAction.REJECT: "plan.rejected",
        }[action],
        details={"comment": data.comment} if data.comment else None,
    )
    db.commit()
    db.refresh(plan)
    return to_out(plan, is_latest=True)


# --- approval -----------------------------------------------------------------------------


def approve(
    db: Session, settings: Settings, owner_id: uuid.UUID, plan_id: uuid.UUID, data: ApproveIn
) -> ApprovalOut:
    plan = _plan(db, owner_id, plan_id)
    task = _lock_task(db, owner_id, plan.task_id)
    db.refresh(plan)
    if task.status is TaskStatus.APPROVED:
        raise _fail(
            db,
            ConflictError(
                "A plan version of this task is already approved. Revoke it first.",
                code="ALREADY_APPROVED",
            ),
        )
    if task.status is not TaskStatus.AWAITING_APPROVAL:
        raise _fail(
            db,
            ConflictError(
                f"Plans can't be approved while the task is {task.status.value.replace('_', ' ')}.",
                code="TASK_NOT_REVIEWABLE",
                details={"task_status": task.status.value},
            ),
        )
    _require_latest(db, plan)
    if plan.version != data.plan_version or plan.content_hash != data.content_hash:
        raise _fail(
            db,
            ConflictError(
                "The plan changed since you reviewed it. Review the current version before "
                "approving.",
                code="PLAN_CHANGED_SINCE_VIEWED",
                details={"plan_version": plan.version, "content_hash": plan.content_hash},
            ),
        )
    try:
        content = _content(plan)
    except ValidationError:
        raise _fail(
            db,
            AppError(
                "The stored plan does not pass validation and can't be approved.",
                code="PLAN_VALIDATION_FAILED",
                status_code=422,
            ),
        ) from None
    if content_hash(content) != plan.content_hash:
        raise _fail(
            db,
            ConflictError(
                "The plan's stored content does not match its hash; it can't be approved.",
                code="PLAN_INTEGRITY_FAILED",
            ),
        )
    if problems := structural_problems(content, limit_policy(settings), check_urls=False):
        raise _fail(
            db,
            AppError(
                "The plan has problems and can't be approved. Edit it first.",
                code="PLAN_VALIDATION_FAILED",
                status_code=422,
                details={"problems": problems},
            ),
        )
    hints = TaskHints.model_validate(task.hints or {})
    task_ctx = TaskContext(
        title=task.title,
        objective=task.objective,
        notes=task.description,
        required_fields=tuple(hints.required_fields),
        scope_constraints=hints.scope_constraints,
    )
    if mismatch := consistency_problems(content, task_ctx):
        raise _fail(
            db,
            AppError(
                "This plan is about a different topic than the research task, so it can't be "
                "approved. Regenerate it, or edit the plan to match the task.",
                code="PLAN_TASK_MISMATCH",
                status_code=422,
                details={"problems": mismatch},
            ),
        )
    if plan.status != PlanStatus.UNDER_REVIEW.value:
        raise _fail(
            db,
            ConflictError(
                "Start the review of this version before approving it."
                if plan.status
                in (
                    PlanStatus.GENERATED.value,
                    PlanStatus.CHANGES_REQUESTED.value,
                    PlanStatus.APPROVAL_REVOKED.value,
                )
                else f"A plan that is {plan.status.replace('_', ' ')} can't be approved.",
                code="INVALID_PLAN_TRANSITION",
                details={"status": plan.status},
            ),
        )
    approval = PlanApproval(
        plan_id=plan.id,
        task_id=task.id,
        owner_id=owner_id,
        plan_version=plan.version,
        content_hash=plan.content_hash,
        status=ApprovalStatus.ACTIVE.value,
        approved_by=owner_id,
        limits_snapshot=content.limits.model_dump(mode="json"),
    )
    db.add(approval)
    try:
        db.flush()
    except IntegrityError as exc:
        raise _fail(
            db,
            ConflictError(
                "This task already has an approved plan version.", code="ALREADY_APPROVED"
            ),
        ) from exc
    set_status(
        db,
        plan,
        PlanStatus.APPROVED,
        actor_id=owner_id,
        action="plan.approved",
        details={
            "approval_id": str(approval.id),
            "content_hash": plan.content_hash,
            "comment": data.comment,
        },
    )
    task_service.transition(
        db,
        task,
        TaskStatus.APPROVED,
        actor_id=owner_id,
        reason=f"plan version {plan.version} approved",
    )
    db.commit()
    db.refresh(approval)
    return _approval_out(approval, _names(db, {owner_id}))


def revoke(db: Session, owner_id: uuid.UUID, plan_id: uuid.UUID, data: RevokeIn) -> ApprovalOut:
    plan = _plan(db, owner_id, plan_id)
    task = _lock_task(db, owner_id, plan.task_id)
    approval = db.scalar(
        select(PlanApproval)
        .where(PlanApproval.id == data.approval_id, PlanApproval.owner_id == owner_id)
        .with_for_update()
    )
    if approval is None or approval.plan_id != plan.id:
        raise _fail(db, NotFoundError("Approval not found.", code="APPROVAL_NOT_FOUND"))
    if approval.status != ApprovalStatus.ACTIVE.value:
        raise _fail(
            db,
            ConflictError(
                f"This approval is already {approval.status}.", code="APPROVAL_NOT_ACTIVE"
            ),
        )
    if task.status is not TaskStatus.APPROVED:
        # Queued, running or paused tasks have entered execution (future phases).
        raise _fail(
            db,
            ConflictError(
                "Approval can't be revoked while the task is "
                f"{task.status.value.replace('_', ' ')}.",
                code="PLAN_IN_EXECUTION",
                details={"task_status": task.status.value},
            ),
        )
    db.refresh(plan)
    now = datetime.now(UTC)
    approval.status = ApprovalStatus.REVOKED.value
    approval.revoked_at = now
    approval.revoked_by = owner_id
    approval.revocation_reason = data.reason
    set_status(
        db,
        plan,
        PlanStatus.APPROVAL_REVOKED,
        actor_id=owner_id,
        action="plan.approval_revoked",
        details={"approval_id": str(approval.id), "reason": data.reason},
    )
    task_service.transition(
        db,
        task,
        TaskStatus.AWAITING_APPROVAL,
        actor_id=owner_id,
        reason=f"approval of plan version {plan.version} revoked",
    )
    db.commit()
    db.refresh(approval)
    return _approval_out(approval, _names(db, {approval.approved_by, owner_id}))
