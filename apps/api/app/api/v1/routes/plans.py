"""Research plan endpoints: generation (Phase 3), review and approval (Phase 4). No execution.

Task-scoped routes live under ``/tasks`` like the rest of the task API (Development
Prompt 03 named ``/research-tasks``; the existing prefix is kept so there is one task API).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.ai.router import ModelRouter
from app.api.deps import AppSettings, CurrentUser, DbSession
from app.api.v1.routes.ai_providers import AdapterFactoryDep
from app.core.db import get_session_factory
from app.core.errors import NotFoundError
from app.domain.plan_diff import PlanDiff
from app.schemas.common import ErrorResponse
from app.schemas.plan import (
    ApprovalOut,
    ApproveIn,
    EligibilityOut,
    PlanGenerateIn,
    PlanReviewOut,
    PlanSaveIn,
    PlanVersionOut,
    ResearchPlanOut,
    ResearchPlanSummaryOut,
    ReviewDecisionIn,
    ReviewEventOut,
    RevokeIn,
)
from app.services import plan_review_service, planner_service
from app.services.ai_service import AIService
from app.services.execution_eligibility import check_execution_eligibility

router = APIRouter(
    tags=["research plans"],
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)

GENERATION_ERRORS = {
    409: {
        "model": ErrorResponse,
        "description": "Already generating, task not plannable, or no planner model",
    },
    422: {"model": ErrorResponse},
    502: {"model": ErrorResponse, "description": "The planner's output failed validation"},
    503: {"model": ErrorResponse, "description": "No planner model available / rate-limited"},
    504: {"model": ErrorResponse, "description": "The planner model timed out"},
}


def get_ai_service(settings: AppSettings, adapters: AdapterFactoryDep) -> AIService:
    return AIService(ModelRouter(get_session_factory(), settings, adapters))


AIServiceDep = Annotated[AIService, Depends(get_ai_service)]


@router.post(
    "/tasks/{task_id}/plans/generate",
    response_model=ResearchPlanOut,
    status_code=status.HTTP_201_CREATED,
    responses=GENERATION_ERRORS,
    summary="Generate a new research plan version with the planner model (does not start research)",
)
def generate_plan(
    task_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    settings: AppSettings,
    ai: AIServiceDep,
    data: PlanGenerateIn | None = None,
) -> ResearchPlanOut:
    return planner_service.generate_plan(
        db, ai, settings, user.id, task_id, feedback=(data or PlanGenerateIn()).feedback
    )


@router.get(
    "/tasks/{task_id}/plans",
    response_model=list[ResearchPlanSummaryOut],
    summary="All plan versions of a task, newest first",
)
def list_plans(
    task_id: uuid.UUID, user: CurrentUser, db: DbSession
) -> list[ResearchPlanSummaryOut]:
    return planner_service.list_plans(db, user.id, task_id)


@router.get(
    "/tasks/{task_id}/plans/latest",
    response_model=ResearchPlanOut,
    summary="The newest plan version of a task",
)
def latest_plan(task_id: uuid.UUID, user: CurrentUser, db: DbSession) -> ResearchPlanOut:
    return planner_service.latest_plan(db, user.id, task_id)


@router.get(
    "/tasks/{task_id}/plans/{plan_id}",
    response_model=ResearchPlanOut,
    summary="One plan version of a task",
)
def get_task_plan(
    task_id: uuid.UUID, plan_id: uuid.UUID, user: CurrentUser, db: DbSession
) -> ResearchPlanOut:
    return planner_service.get_task_plan(db, user.id, task_id, plan_id)


@router.get("/research-plans/{plan_id}", response_model=ResearchPlanOut, summary="A plan version")
def get_plan(plan_id: uuid.UUID, user: CurrentUser, db: DbSession) -> ResearchPlanOut:
    return planner_service.get_plan(db, user.id, plan_id)


@router.post(
    "/research-plans/{plan_id}/regenerate",
    response_model=ResearchPlanOut,
    status_code=status.HTTP_201_CREATED,
    responses=GENERATION_ERRORS,
    summary="Generate a new version based on this one (earlier versions are kept)",
)
def regenerate_plan(
    plan_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    settings: AppSettings,
    ai: AIServiceDep,
    data: PlanGenerateIn | None = None,
) -> ResearchPlanOut:
    return planner_service.regenerate_plan(
        db, ai, settings, user.id, plan_id, feedback=(data or PlanGenerateIn()).feedback
    )


# --- review & approval (Phase 4) ------------------------------------------------------

REVIEW_ERRORS = {
    409: {"model": ErrorResponse, "description": "Stale version or state, or not allowed now"},
    422: {"model": ErrorResponse, "description": "Validation failed"},
}


@router.get(
    "/research-plans/{plan_id}/review",
    response_model=PlanReviewOut,
    summary="A plan version with review state, allowed actions, approval and eligibility",
)
def get_review(
    plan_id: uuid.UUID, user: CurrentUser, db: DbSession, settings: AppSettings
) -> PlanReviewOut:
    return plan_review_service.get_review(db, settings, user.id, plan_id)


@router.put(
    "/research-plans/{plan_id}/review",
    response_model=ResearchPlanOut,
    status_code=status.HTTP_201_CREATED,
    responses=REVIEW_ERRORS,
    summary="Save edits to this version as a new immutable version",
)
def save_review_edits(
    plan_id: uuid.UUID, data: PlanSaveIn, user: CurrentUser, db: DbSession, settings: AppSettings
) -> ResearchPlanOut:
    return plan_review_service.save_edit(db, settings, user.id, plan_id, data)


@router.post(
    "/research-plans/{plan_id}/review-decision",
    response_model=ResearchPlanOut,
    responses=REVIEW_ERRORS,
    summary="Start review, request changes, or reject this version",
)
def review_decision(
    plan_id: uuid.UUID, data: ReviewDecisionIn, user: CurrentUser, db: DbSession
) -> ResearchPlanOut:
    return plan_review_service.decide(db, user.id, plan_id, data)


@router.get(
    "/research-plans/{plan_id}/versions",
    response_model=list[PlanVersionOut],
    summary="All versions of this plan's task, newest first",
)
def list_versions(plan_id: uuid.UUID, user: CurrentUser, db: DbSession) -> list[PlanVersionOut]:
    return plan_review_service.list_versions(db, user.id, plan_id)


@router.get(
    "/research-plans/{plan_id}/compare",
    response_model=PlanDiff,
    summary="Changes from another version (`against`) to this one",
)
def compare_versions(
    plan_id: uuid.UUID,
    against: Annotated[uuid.UUID, Query(description="The version to compare with")],
    user: CurrentUser,
    db: DbSession,
) -> PlanDiff:
    return plan_review_service.compare(db, user.id, plan_id, against)


@router.post(
    "/research-plans/{plan_id}/approve",
    response_model=ApprovalOut,
    status_code=status.HTTP_201_CREATED,
    responses=REVIEW_ERRORS,
    summary="Approve this exact version (does not start research)",
)
def approve_plan(
    plan_id: uuid.UUID, data: ApproveIn, user: CurrentUser, db: DbSession, settings: AppSettings
) -> ApprovalOut:
    return plan_review_service.approve(db, settings, user.id, plan_id, data)


@router.post(
    "/research-plans/{plan_id}/revoke-approval",
    response_model=ApprovalOut,
    responses=REVIEW_ERRORS,
    summary="Revoke this version's approval (the record is kept)",
)
def revoke_approval(
    plan_id: uuid.UUID, data: RevokeIn, user: CurrentUser, db: DbSession
) -> ApprovalOut:
    return plan_review_service.revoke(db, user.id, plan_id, data)


@router.get(
    "/research-plans/{plan_id}/approval-history",
    response_model=list[ApprovalOut],
    summary="Every approval of this plan's task, newest first",
)
def approval_history(plan_id: uuid.UUID, user: CurrentUser, db: DbSession) -> list[ApprovalOut]:
    return plan_review_service.approval_history(db, user.id, plan_id)


@router.get(
    "/research-plans/{plan_id}/review-history",
    response_model=list[ReviewEventOut],
    summary="Review events of every version of this plan's task, newest first",
)
def review_history(plan_id: uuid.UUID, user: CurrentUser, db: DbSession) -> list[ReviewEventOut]:
    return plan_review_service.review_history(db, user.id, plan_id)


@router.get(
    "/tasks/{task_id}/execution-eligibility",
    response_model=EligibilityOut,
    summary="Whether a future research run would be allowed (checks only; runs nothing)",
)
def execution_eligibility(
    task_id: uuid.UUID, user: CurrentUser, db: DbSession, settings: AppSettings
) -> EligibilityOut:
    result = check_execution_eligibility(db, settings, user.id, task_id)
    if any(r.code == "TASK_NOT_FOUND" for r in result.reasons):
        raise NotFoundError("Research task not found.")
    return result
