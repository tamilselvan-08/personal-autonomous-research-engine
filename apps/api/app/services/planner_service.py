"""Research planner: generates, validates, versions and reads research plans (Phase 3).

Generation only plans. Nothing here searches, fetches, schedules or starts research.

Flow for one generation:

1. Claim the task: lock its row, check it is plannable (draft / awaiting approval), and
   move it to ``planning``. A second request for the same task now gets 409 — that is the
   duplicate-generation guard. A task stuck in ``planning`` (e.g. after a crash) can be
   claimed again after ``planner_stale_after_minutes``.
2. Call the planner role through ``AIService`` → ``ModelRouter``. The router chooses the
   model (the planner chain, or the default chain if the planner has none), retries,
   falls back and repairs invalid output (bounded by ``planner_max_repairs``). This module
   never selects a provider and never calls LiteLLM.
3. Finalise deterministically (``app.domain.research_plan``), hash, and insert a new
   immutable version; the task moves to ``awaiting_approval``.
4. On any failure the task returns to the status it had before, and the error is mapped
   to a clear API error without internal details.
"""

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.errors import ErrorClass
from app.ai.router import (
    AINotConfiguredError,
    AIProviderConfigError,
    AIRequestRejectedError,
    AIRoutingError,
)
from app.core.config import Settings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.domain import task_state
from app.domain.research_plan import (
    LimitPolicy,
    ModelPrices,
    TaskContext,
    consistency_problems,
    content_hash,
    finalise_plan,
    validate_draft,
)
from app.models import AIModel, ModelRoute, ResearchPlan, ResearchTask, TaskStatus, UsageRecord
from app.models.enums import ModelRole, PlanSource, PlanStatus
from app.repositories import plan_repository
from app.schemas.plan import (
    SCHEMA_VERSION,
    PlanDraft,
    PlanGenerationOut,
    PlanValidationOut,
    ResearchPlanContent,
    ResearchPlanOut,
    ResearchPlanSummaryOut,
)
from app.schemas.task import TaskHints
from app.services import audit_service, plan_lifecycle_service, task_service
from app.services.ai_service import AIService
from app.services.planner_prompt import (
    PROMPT_VERSION,
    build_planner_prompt,
    task_input_snapshot,
)

logger = logging.getLogger("pare.planner")

PLAN_NOT_FOUND = "Research plan not found."
MAX_PREVIOUS_PLAN_CHARS = 30_000


def limit_policy(settings: Settings) -> LimitPolicy:
    return LimitPolicy(
        default_max_target_entities=settings.plan_default_max_target_entities,
        default_max_pages_per_entity=settings.plan_default_max_pages_per_entity,
        default_max_depth=settings.plan_default_max_depth,
        default_max_execution_minutes=settings.plan_default_max_execution_minutes,
        default_max_ai_cost_usd=settings.plan_default_max_ai_cost_usd,
        ceiling_max_target_entities=settings.plan_ceiling_max_target_entities,
        ceiling_max_subtasks=settings.plan_ceiling_max_subtasks,
        ceiling_max_search_queries=settings.plan_ceiling_max_search_queries,
        ceiling_max_pages_per_entity=settings.plan_ceiling_max_pages_per_entity,
        ceiling_max_depth=settings.plan_ceiling_max_depth,
        ceiling_max_execution_minutes=settings.plan_ceiling_max_execution_minutes,
        ceiling_max_ai_cost_usd=settings.plan_ceiling_max_ai_cost_usd,
    )


# --- reading ------------------------------------------------------------------------------


def _summary(plan: ResearchPlan) -> ResearchPlanSummaryOut:
    return ResearchPlanSummaryOut(
        id=plan.id,
        task_id=plan.task_id,
        version=plan.version,
        status=PlanStatus(plan.status),
        source=PlanSource(plan.source),
        title=str(plan.content.get("title", "")),
        content_hash=plan.content_hash,
        planner_provider=plan.planner_provider,
        planner_model=plan.planner_model,
        routing_role=plan.routing_role,
        created_at=plan.created_at,
    )


def to_out(plan: ResearchPlan, *, is_latest: bool) -> ResearchPlanOut:
    content = ResearchPlanContent.model_validate(plan.content)
    return ResearchPlanOut(
        **_summary(plan).model_dump(),
        parent_plan_id=plan.parent_plan_id,
        schema_version=plan.schema_version,
        prompt_version=plan.prompt_version,
        feedback=plan.feedback,
        objective_summary=content.objective_summary,
        content=content,
        validation=PlanValidationOut.model_validate(plan.validation),
        generation=PlanGenerationOut.model_validate(plan.generation),
        input_snapshot=plan.input_snapshot,
        is_latest=is_latest,
    )


def _task(db: Session, owner_id: uuid.UUID, task_id: uuid.UUID) -> ResearchTask:
    task = db.scalar(
        select(ResearchTask).where(ResearchTask.id == task_id, ResearchTask.owner_id == owner_id)
    )
    if task is None:
        raise NotFoundError("Research task not found.")
    return task


def list_plans(
    db: Session, owner_id: uuid.UUID, task_id: uuid.UUID
) -> list[ResearchPlanSummaryOut]:
    _task(db, owner_id, task_id)
    return [_summary(p) for p in plan_repository.list_for_task(db, owner_id, task_id)]


def get_plan(db: Session, owner_id: uuid.UUID, plan_id: uuid.UUID) -> ResearchPlanOut:
    plan = plan_repository.get(db, owner_id, plan_id)
    if plan is None:
        raise NotFoundError(PLAN_NOT_FOUND, code="PLAN_NOT_FOUND")
    latest = plan_repository.latest_version(db, plan.task_id)
    return to_out(plan, is_latest=plan.version == latest)


def get_task_plan(
    db: Session, owner_id: uuid.UUID, task_id: uuid.UUID, plan_id: uuid.UUID
) -> ResearchPlanOut:
    _task(db, owner_id, task_id)
    out = get_plan(db, owner_id, plan_id)
    if out.task_id != task_id:
        raise NotFoundError(PLAN_NOT_FOUND, code="PLAN_NOT_FOUND")
    return out


def latest_plan(db: Session, owner_id: uuid.UUID, task_id: uuid.UUID) -> ResearchPlanOut:
    _task(db, owner_id, task_id)
    plan = plan_repository.latest(db, owner_id, task_id)
    if plan is None:
        raise NotFoundError("This task has no research plan yet.", code="PLAN_NOT_FOUND")
    return to_out(plan, is_latest=True)


# --- generation ---------------------------------------------------------------------------


def _claim(
    db: Session, settings: Settings, owner_id: uuid.UUID, task_id: uuid.UUID
) -> tuple[ResearchTask, TaskStatus]:
    """Lock the task, check it can be planned, and move it to PLANNING. Commits."""
    task = db.scalar(
        select(ResearchTask)
        .where(ResearchTask.id == task_id, ResearchTask.owner_id == owner_id)
        .with_for_update(of=ResearchTask)
    )
    if task is None:
        db.rollback()
        raise NotFoundError("Research task not found.")
    previous = task.status
    if previous is TaskStatus.PLANNING:
        stale_before = datetime.now(UTC) - timedelta(minutes=settings.planner_stale_after_minutes)
        if task.status_changed_at > stale_before:
            db.rollback()
            raise ConflictError(
                "A plan is already being generated for this task. Wait for it to finish.",
                code="PLAN_GENERATION_IN_PROGRESS",
            )
        # Stale claim (the generating process died): recover to a plannable state.
        has_plans = plan_repository.count_for_task(db, task.id) > 0
        previous = TaskStatus.AWAITING_APPROVAL if has_plans else TaskStatus.DRAFT
        task_service.transition(
            db, task, previous, actor_id=owner_id, reason="stale planning recovered"
        )
    if previous not in task_state.PLANNABLE_STATUSES:
        db.rollback()
        raise ConflictError(
            f"A plan can't be generated while the task is {previous.value.replace('_', ' ')}.",
            code="TASK_NOT_PLANNABLE",
            details={"status": previous.value},
        )
    task_service.transition(
        db, task, TaskStatus.PLANNING, actor_id=owner_id, reason="plan generation started"
    )
    db.commit()
    db.refresh(task)
    return task, previous


def _release(
    db: Session,
    owner_id: uuid.UUID,
    task_id: uuid.UUID,
    previous: TaskStatus,
    *,
    error_code: str,
    error_class: str | None,
) -> None:
    """Return a task to its pre-generation status after a failure. Never raises."""
    try:
        db.rollback()
        task = db.scalar(
            select(ResearchTask)
            .where(ResearchTask.id == task_id, ResearchTask.owner_id == owner_id)
            .with_for_update(of=ResearchTask)
        )
        if task is None or task.status is not TaskStatus.PLANNING:
            db.rollback()
            return
        task_service.transition(
            db, task, previous, actor_id=owner_id, reason="plan generation failed"
        )
        audit_service.record(
            db,
            actor_id=owner_id,
            action="plan.generation_failed",
            entity_type="research_task",
            entity_id=task.id,
            data={"code": error_code, "error_class": error_class},
        )
        db.commit()
    except Exception:  # noqa: BLE001 - must not mask the original error
        db.rollback()
        logger.exception("Could not release a task after a failed plan generation")


def _extractor_prices(db: Session, owner_id: uuid.UUID) -> ModelPrices | None:
    """Prices of the model expected to extract data (extractor chain, else default)."""
    for role in (ModelRole.EXTRACTOR, ModelRole.DEFAULT):
        model = db.scalar(
            select(AIModel)
            .join(ModelRoute, ModelRoute.model_id == AIModel.id)
            .where(
                ModelRoute.owner_id == owner_id,
                ModelRoute.role == role.value,
                ModelRoute.position == 0,
            )
        )
        if model is not None:
            if model.input_price_per_mtok is None or model.output_price_per_mtok is None:
                return None
            return ModelPrices(
                model_label=f"{model.provider.display_name} / {model.model_identifier}",
                input_per_mtok=model.input_price_per_mtok,
                output_per_mtok=model.output_price_per_mtok,
            )
    return None


def _measured(db: Session, owner_id: uuid.UUID, call_id: uuid.UUID) -> dict[str, Any]:
    count, tin, tout, cost = db.execute(
        select(
            func.count(),
            func.sum(UsageRecord.input_tokens),
            func.sum(UsageRecord.output_tokens),
            func.sum(UsageRecord.est_cost_usd),
        ).where(UsageRecord.owner_id == owner_id, UsageRecord.call_id == call_id)
    ).one()
    return {
        "attempts": int(count or 0),
        "input_tokens": int(tin) if tin is not None else None,
        "output_tokens": int(tout) if tout is not None else None,
        "est_cost_usd": str(Decimal(cost).quantize(Decimal("0.000001"))) if cost else None,
    }


def _previous_plan_for_prompt(plan: ResearchPlan) -> dict[str, Any]:
    keys = (
        "title",
        "objective_summary",
        "scope",
        "research_questions",
        "data_fields",
        "suggested_fields",
        "subtasks",
        "source_strategy",
        "verification_strategy",
        "limits",
        "risks",
    )
    compact: dict[str, Any] = {k: plan.content.get(k) for k in keys}
    if len(json.dumps(compact, ensure_ascii=False)) > MAX_PREVIOUS_PLAN_CHARS:
        compact = {
            "title": plan.content.get("title"),
            "objective_summary": plan.content.get("objective_summary"),
            "data_fields": [f.get("field_name") for f in plan.content.get("data_fields", [])],
            "subtasks": [s.get("title") for s in plan.content.get("subtasks", [])],
        }
    return {"version": plan.version, **compact}


def _map_ai_error(exc: AIRoutingError) -> AppError:
    attempts = [
        {
            "provider": a.provider_name,
            "model": a.model_identifier,
            "outcome": a.outcome,
            "error_class": a.error_class,
            "message": a.message,
        }
        for a in exc.attempts
    ]
    details = {
        "error_class": exc.error_class.value if exc.error_class else None,
        "attempts": attempts,
    }
    if isinstance(exc, AINotConfiguredError):
        return AppError(
            "No planner model is configured. In AI Providers, choose a primary model for the "
            "Planner role (or the Default chain).",
            code="PLANNER_NOT_CONFIGURED",
            status_code=409,
            details=details,
        )
    if isinstance(exc, AIProviderConfigError):
        return AppError(
            f"The planner model could not be used: {exc.message}",
            code="PLANNER_PROVIDER_ERROR",
            status_code=409,
            details=details,
        )
    if isinstance(exc, AIRequestRejectedError):
        return AppError(
            f"The planner model rejected the request: {exc.message}",
            code="PLANNER_REQUEST_REJECTED",
            status_code=422,
            details=details,
        )
    if exc.error_class is ErrorClass.INVALID_RESPONSE and any(
        "does not match the research task" in (a.message or "") for a in exc.attempts[-1:]
    ):
        return AppError(
            "The planner returned a plan about a different topic than this research task, "
            "even after being asked to correct it. Nothing was saved. Check the planner model "
            "in AI Providers: a test stub or a misconfigured model can return a fixed plan.",
            code="PLAN_TASK_MISMATCH",
            status_code=422,
            details=details,
        )
    if exc.error_class is ErrorClass.INVALID_RESPONSE:
        return AppError(
            "The planner's reply did not pass validation, even after repair attempts. "
            "Try again, or use a more capable planner model.",
            code="PLAN_INVALID_OUTPUT",
            status_code=502,
            details=details,
        )
    if exc.error_class is ErrorClass.TIMEOUT:
        return AppError(
            "The planner model did not answer in time. Try again.",
            code="PLANNER_TIMEOUT",
            status_code=504,
            details=details,
        )
    if exc.error_class is ErrorClass.RATE_LIMITED:
        return AppError(
            "The planner model is rate-limited. Try again shortly.",
            code="PLANNER_RATE_LIMITED",
            status_code=503,
            details=details,
        )
    return AppError(
        "No planner model is currently available. Check AI Providers and try again.",
        code="PLANNER_UNAVAILABLE",
        status_code=503,
        details=details,
    )


def generate_plan(
    db: Session,
    ai: AIService,
    settings: Settings,
    owner_id: uuid.UUID,
    task_id: uuid.UUID,
    *,
    feedback: str | None = None,
    parent: ResearchPlan | None = None,
) -> ResearchPlanOut:
    task, previous = _claim(db, settings, owner_id, task_id)
    policy = limit_policy(settings)
    hints = TaskHints.model_validate(task.hints or {})
    snapshot = task_input_snapshot(
        title=task.title,
        objective=task.objective,
        notes=task.description,
        project_name=task.project.name if task.project else None,
        hints=hints.model_dump(),
    )
    task_ctx = TaskContext.from_snapshot(snapshot)
    # An earlier version is shown to the planner only if it is about this task: an unrelated
    # plan in the prompt would pull the model back to the wrong topic.
    parent_payload = None
    if parent is not None and not consistency_problems(
        ResearchPlanContent.model_validate(parent.content), task_ctx
    ):
        parent_payload = _previous_plan_for_prompt(parent)
    prompt = build_planner_prompt(
        task_input=snapshot,
        feedback=feedback,
        previous_plan=parent_payload,
        previous_plan_omitted=parent is not None and parent_payload is None,
    )
    try:
        result = ai.complete_structured(
            owner_id=owner_id,
            schema=PlanDraft,
            messages=prompt.messages,
            role=ModelRole.PLANNER,
            max_output_tokens=settings.planner_max_output_tokens,
            temperature=0.2,
            timeout_seconds=settings.planner_timeout_seconds,
            max_repairs=settings.planner_max_repairs,
            validate=lambda draft: validate_draft(draft, policy, task_ctx),
        )
        content, report = finalise_plan(
            result.data, hints, policy, _extractor_prices(db, owner_id), task=task_ctx
        )
        measured = _measured(db, owner_id, result.call_id)
        repairs = sum(
            1 for a in result.attempts if a.error_class == ErrorClass.INVALID_RESPONSE.value
        )
        plan = _save(
            db,
            owner_id,
            task_id,
            content=content,
            snapshot=snapshot,
            feedback=feedback,
            parent=parent,
            warnings=report.warnings,
            repairs=repairs,
            generation={
                **measured,
                "latency_ms": result.latency_ms,
                "used_fallback": result.used_fallback,
                "call_id": str(result.call_id),
            },
            provider=result.provider_name,
            model=result.model_identifier,
            model_id=result.model_id,
            routing_role=result.routing_role or ModelRole.PLANNER.value,
        )
    except AIRoutingError as exc:
        app_error = _map_ai_error(exc)
        _release(
            db,
            owner_id,
            task_id,
            previous,
            error_code=app_error.code,
            error_class=exc.error_class.value if exc.error_class else None,
        )
        raise app_error from None
    except Exception as exc:
        code = getattr(exc, "code", None) or "PLAN_GENERATION_FAILED"
        _release(db, owner_id, task_id, previous, error_code=str(code), error_class=None)
        raise
    return to_out(plan, is_latest=True)


def _save(
    db: Session,
    owner_id: uuid.UUID,
    task_id: uuid.UUID,
    *,
    content: ResearchPlanContent,
    snapshot: dict[str, Any],
    feedback: str | None,
    parent: ResearchPlan | None,
    warnings: list[str],
    repairs: int,
    generation: dict[str, Any],
    provider: str,
    model: str,
    model_id: uuid.UUID | None,
    routing_role: str,
) -> ResearchPlan:
    db.rollback()  # start a fresh transaction
    task = db.scalar(
        select(ResearchTask)
        .where(ResearchTask.id == task_id, ResearchTask.owner_id == owner_id)
        .with_for_update(of=ResearchTask)
    )
    if task is None:
        raise NotFoundError("Research task not found.")
    version = plan_repository.latest_version(db, task_id) + 1
    plan = ResearchPlan(
        task_id=task_id,
        owner_id=owner_id,
        version=version,
        parent_plan_id=parent.id if parent is not None else None,
        schema_version=SCHEMA_VERSION,
        status=PlanStatus.GENERATED.value,
        source=(PlanSource.REGENERATED if parent is not None else PlanSource.GENERATED).value,
        content=content.model_dump(mode="json"),
        content_hash=content_hash(content),
        input_snapshot=snapshot,
        feedback=feedback,
        validation={"warnings": warnings, "repairs": repairs},
        planner_provider=provider[:100],
        planner_model=model[:200],
        planner_model_id=model_id,
        routing_role=routing_role,
        prompt_version=PROMPT_VERSION,
        generation=generation,
    )
    db.add(plan)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            "Another plan version was saved at the same time. Try again.",
            code="PLAN_VERSION_CONFLICT",
        ) from exc
    # Earlier versions become superseded (Phase 4 lifecycle); approval is never inherited.
    plan_lifecycle_service.supersede_previous(db, task, plan, actor_id=owner_id)
    if task.status is TaskStatus.PLANNING:
        task_service.transition(
            db, task, TaskStatus.AWAITING_APPROVAL, actor_id=owner_id, reason="plan generated"
        )
    audit_service.record(
        db,
        actor_id=owner_id,
        action="plan.generated",
        entity_type="research_plan",
        entity_id=plan.id,
        data={
            "task_id": str(task_id),
            "version": version,
            "content_hash": plan.content_hash,
            "model": model,
            "source": plan.source,
        },
    )
    db.commit()
    db.refresh(plan)
    return plan


def regenerate_plan(
    db: Session,
    ai: AIService,
    settings: Settings,
    owner_id: uuid.UUID,
    plan_id: uuid.UUID,
    *,
    feedback: str | None = None,
) -> ResearchPlanOut:
    parent = plan_repository.get(db, owner_id, plan_id)
    if parent is None:
        raise NotFoundError(PLAN_NOT_FOUND, code="PLAN_NOT_FOUND")
    return generate_plan(
        db, ai, settings, owner_id, parent.task_id, feedback=feedback, parent=parent
    )
