"""Read-only views of runs for the Execution API. Everything is owner-scoped: another user's
run or task is reported as not found, never as forbidden."""

import uuid
from collections import Counter
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.models import CapturedSource, ExtractedClaim, Report, ResearchTask, TaskRun
from app.models.enums import ExtractionStatus, SourceStatus
from app.models.extraction import SourceExtraction
from app.schemas.common import Page, PaginationParams, make_page
from app.schemas.run import (
    CitedSourceOut,
    ClaimCounts,
    ClaimOut,
    ReportOut,
    RunOut,
    RunSummaryOut,
    SourceOut,
)

TERMINAL_RUN_STATUSES = frozenset({"completed", "failed", "cancelled"})


def get_owned_run(db: Session, owner_id: uuid.UUID, run_id: uuid.UUID) -> TaskRun:
    run = db.scalar(select(TaskRun).where(TaskRun.id == run_id, TaskRun.owner_id == owner_id))
    if run is None:
        raise NotFoundError("Run not found.")
    return run


def _report_id(db: Session, run_id: uuid.UUID) -> uuid.UUID | None:
    return db.scalar(select(Report.id).where(Report.run_id == run_id))


def _summary_fields(run: TaskRun, report_id: uuid.UUID | None) -> dict[str, Any]:
    return {
        "id": run.id,
        "task_id": run.task_id,
        "status": run.status,
        "trigger": run.trigger,
        "plan_version": run.plan_version,
        "attempt": run.attempt,
        "max_attempts": run.max_attempts,
        "current_step": run.current_step,
        "scheduled_for": run.scheduled_for,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "created_at": run.created_at,
        "error_code": run.error_code,
        "report_id": report_id,
    }


def run_out(db: Session, run: TaskRun) -> RunOut:
    checkpoint = run.checkpoint or {}
    sources = Counter(
        db.scalars(select(CapturedSource.status).where(CapturedSource.run_id == run.id))
    )
    claims = dict(
        db.execute(
            select(ExtractedClaim.status, func.count())
            .where(ExtractedClaim.run_id == run.id)
            .group_by(ExtractedClaim.status)
        ).all()
    )
    failed = db.scalar(
        select(func.count()).where(
            SourceExtraction.run_id == run.id,
            SourceExtraction.status == ExtractionStatus.FAILED.value,
        )
    )
    return RunOut(
        **_summary_fields(run, _report_id(db, run.id)),
        completed_steps=[str(s) for s in checkpoint.get("completed_steps", [])],
        stop_reason=checkpoint.get("stop_reason"),
        checkpoint_at=run.checkpoint_at,
        error_message=run.error_message,
        sources={s.value: sources.get(s.value, 0) for s in SourceStatus},
        claims=ClaimCounts(
            supported=claims.get("supported", 0),
            unsupported=claims.get("unsupported", 0),
            extraction_failed=failed or 0,
        ),
    )


def get_run(db: Session, owner_id: uuid.UUID, run_id: uuid.UUID) -> RunOut:
    return run_out(db, get_owned_run(db, owner_id, run_id))


def list_runs(
    db: Session, owner_id: uuid.UUID, task_id: uuid.UUID, params: PaginationParams
) -> Page[RunSummaryOut]:
    exists = db.scalar(
        select(ResearchTask.id).where(ResearchTask.id == task_id, ResearchTask.owner_id == owner_id)
    )
    if exists is None:
        raise NotFoundError("Research task not found.")
    where = (TaskRun.task_id == task_id, TaskRun.owner_id == owner_id)
    total = db.scalar(select(func.count()).select_from(TaskRun).where(*where)) or 0
    rows = db.execute(
        select(TaskRun, Report.id)
        .outerjoin(Report, Report.run_id == TaskRun.id)
        .where(*where)
        .order_by(TaskRun.created_at.desc(), TaskRun.id)
        .offset(params.offset)
        .limit(params.page_size)
    ).all()
    items = [RunSummaryOut(**_summary_fields(run, report_id)) for run, report_id in rows]
    return make_page(items, total, params)


def list_sources(
    db: Session, owner_id: uuid.UUID, run_id: uuid.UUID, params: PaginationParams
) -> Page[SourceOut]:
    run = get_owned_run(db, owner_id, run_id)
    where = CapturedSource.run_id == run.id
    total = db.scalar(select(func.count()).select_from(CapturedSource).where(where)) or 0
    rows = db.scalars(
        select(CapturedSource)
        .where(where)
        .order_by(CapturedSource.citation_number.asc().nulls_last(), CapturedSource.fetched_at)
        .offset(params.offset)
        .limit(params.page_size)
    ).all()
    items = [
        SourceOut(
            id=s.id,
            citation_id=s.citation_id,
            url=s.url,
            final_url=s.final_url,
            title=s.title,
            status=s.status,
            reason=s.reason,
            method=s.method,
            http_status=s.http_status,
            fetched_at=s.fetched_at,
            content_hash=s.content_hash,
            text_chars=s.text_chars,
            search_query=s.search_query,
        )
        for s in rows
    ]
    return make_page(items, total, params)


def list_claims(
    db: Session,
    owner_id: uuid.UUID,
    run_id: uuid.UUID,
    params: PaginationParams,
    status: str | None = None,
) -> Page[ClaimOut]:
    run = get_owned_run(db, owner_id, run_id)
    where = [ExtractedClaim.run_id == run.id]
    if status is not None:
        where.append(ExtractedClaim.status == status)
    total = db.scalar(select(func.count()).select_from(ExtractedClaim).where(*where)) or 0
    rows = db.scalars(
        select(ExtractedClaim)
        .where(*where)
        .order_by(
            ExtractedClaim.citation_number, ExtractedClaim.created_at, ExtractedClaim.field_name
        )
        .offset(params.offset)
        .limit(params.page_size)
    ).all()
    items = [
        ClaimOut(
            id=c.id,
            source_id=c.source_id,
            citation_id=f"S{c.citation_number}",
            entity_name=c.entity_name,
            field_name=c.field_name,
            value=c.value,
            quote=c.quote,
            status=c.status,
            reason=c.reason,
            created_at=c.created_at,
        )
        for c in rows
    ]
    return make_page(items, total, params)


def get_report(db: Session, owner_id: uuid.UUID, run_id: uuid.UUID) -> ReportOut:
    run = get_owned_run(db, owner_id, run_id)
    report = db.scalar(select(Report).where(Report.run_id == run.id))
    if report is None:
        raise NotFoundError(
            "This run has no report yet."
            if run.status not in TERMINAL_RUN_STATUSES
            else "This run has no report.",
            code="REPORT_NOT_READY",
        )
    cited = db.scalars(
        select(CapturedSource)
        .where(
            CapturedSource.run_id == run.id,
            CapturedSource.citation_number.in_(report.cited_numbers or [-1]),
        )
        .order_by(CapturedSource.citation_number)
    ).all()
    return ReportOut(
        id=report.id,
        run_id=report.run_id,
        task_id=report.task_id,
        title=report.title,
        content_markdown=report.content_markdown,
        sources=[
            CitedSourceOut(id=f"S{s.citation_number}", url=s.url, title=s.title) for s in cited
        ],
        content_hash=report.content_hash,
        prompt_version=report.prompt_version,
        provider_name=report.provider_name,
        model_identifier=report.model_identifier,
        est_cost_usd=report.est_cost_usd,
        created_at=report.created_at,
    )
