"""Research plan endpoints (Phase 3: generation and reading only — no approval, no execution).

Task-scoped routes live under ``/tasks`` like the rest of the task API (Development
Prompt 03 named ``/research-tasks``; the existing prefix is kept so there is one task API).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.ai.router import ModelRouter
from app.api.deps import AppSettings, CurrentUser, DbSession
from app.api.v1.routes.ai_providers import AdapterFactoryDep
from app.core.db import get_session_factory
from app.schemas.common import ErrorResponse
from app.schemas.plan import PlanGenerateIn, ResearchPlanOut, ResearchPlanSummaryOut
from app.services import planner_service
from app.services.ai_service import AIService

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
