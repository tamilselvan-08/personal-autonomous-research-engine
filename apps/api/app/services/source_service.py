"""Captured sources of a run: the approved plan a run executes, and the record of every URL
it tried, with stable citation ids ([S1], [S2], ...) for captured pages."""

import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.research_plan import content_hash
from app.fetch.fetcher import FetchOutcome
from app.models import CapturedSource, ResearchPlan, TaskRun
from app.models.enums import SourceStatus
from app.schemas.plan import ResearchPlanContent
from app.services.run_service import lock_owned_run


class RunPlanError(Exception):
    """The run's approved plan is missing or was altered: the run can't continue."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class RunPlan:
    run_id: uuid.UUID
    task_id: uuid.UUID
    owner_id: uuid.UUID
    started_at: datetime
    content: ResearchPlanContent


@dataclass(frozen=True)
class SourceHit:
    """Where a URL was found (from the search step's checkpoint)."""

    url: str
    query: str | None = None
    rank: int | None = None
    engine: str | None = None


def citation_id(number: int) -> str:
    return f"S{number}"


def load_run_plan(db: Session, run_id: uuid.UUID) -> RunPlan:
    """The exact plan version this run was approved for, re-checked against its hash."""
    run = db.get(TaskRun, run_id)
    plan = db.get(ResearchPlan, run.plan_id) if run is not None else None
    db.rollback()  # read-only
    if run is None or plan is None:
        raise RunPlanError("RUN_PLAN_MISSING", "The run's approved plan no longer exists.")
    try:
        content = ResearchPlanContent.model_validate(plan.content)
    except ValidationError as exc:
        raise RunPlanError("RUN_PLAN_INVALID", "The approved plan no longer validates.") from exc
    if plan.content_hash != run.content_hash or content_hash(content) != run.content_hash:
        raise RunPlanError("RUN_PLAN_ALTERED", "The plan differs from the approved version.")
    return RunPlan(
        run_id=run.id,
        task_id=run.task_id,
        owner_id=run.owner_id,
        started_at=run.started_at or datetime.now(UTC),
        content=content,
    )


def attempted_urls(db: Session, run_id: uuid.UUID) -> set[str]:
    urls = set(db.scalars(select(CapturedSource.url).where(CapturedSource.run_id == run_id)))
    db.rollback()
    return urls


def record_source(
    db: Session,
    run_id: uuid.UUID,
    worker_id: str,
    outcome: FetchOutcome,
    hit: SourceHit,
    now: datetime | None = None,
) -> CapturedSource | None:
    """Store one fetch outcome. Captured pages get the run's next citation number. Commits.

    Only the worker holding the run's lease may record (raises LeaseLostError otherwise);
    the run row lock also serialises citation numbering. Returns None if this URL was
    already recorded for the run (a repeated attempt).
    """
    now = now or datetime.now(UTC)
    run = lock_owned_run(db, run_id, worker_id, now)
    captured = outcome.status is SourceStatus.CAPTURED
    number = None
    if captured:
        current = db.scalar(
            select(func.max(CapturedSource.citation_number)).where(CapturedSource.run_id == run.id)
        )
        number = (current or 0) + 1
    source = CapturedSource(
        run_id=run.id,
        task_id=run.task_id,
        owner_id=run.owner_id,
        citation_number=number,
        url=outcome.url,
        final_url=outcome.final_url,
        fetched_at=now,
        method=outcome.method,
        status=outcome.status.value,
        reason=None if captured else (outcome.reason or outcome.status.value.upper()),
        http_status=outcome.http_status,
        content_type=(outcome.content_type or None) and outcome.content_type[:120],
        title=outcome.title[:300] if outcome.title else None,
        content_hash=outcome.content_hash if captured else None,
        extracted_text=outcome.text if captured else None,
        text_chars=len(outcome.text) if captured and outcome.text else None,
        search_query=hit.query[:300] if hit.query else None,
        search_rank=hit.rank,
        search_engine=hit.engine[:50] if hit.engine else None,
    )
    db.add(source)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()  # this URL is already recorded for the run
        return None
    return source


def status_counts(db: Session, run_id: uuid.UUID) -> dict[str, int]:
    rows = db.scalars(select(CapturedSource.status).where(CapturedSource.run_id == run_id))
    counts = Counter(rows)
    db.rollback()
    return {status.value: counts.get(status.value, 0) for status in SourceStatus}
