"""What changed since the previous completed run of the same task.

``generate`` runs in the worker right after a run completes: it stores PARE's deterministic
diff and, when a summarizer model is set, a short AI summary that passed the change guard
(one retry). Any failure of the AI part only drops the summary; a run never fails because of
it. ``get_changes`` serves the stored row, or computes the diff on the fly (no AI) for runs
that completed before this feature existed.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import NotFoundError
from app.domain import run_diff
from app.domain.citation_guard import check_change_summary
from app.models import CapturedSource, ExtractedClaim, RunChange, TaskRun
from app.models.enums import ClaimStatus, ModelRole, RunStatus, SourceStatus
from app.services import report_service
from app.services.ai_service import AIService
from app.services.change_prompt import ChangeSummary, build_change_prompt, to_markdown
from app.services.run_query_service import get_owned_run

logger = logging.getLogger("pare.changes")

MAX_ATTEMPTS = 2


def previous_completed_run(db: Session, run: TaskRun) -> TaskRun | None:
    """The task's latest completed run that finished before ``run``."""
    if run.finished_at is None:
        return None
    return db.scalar(
        select(TaskRun)
        .where(
            TaskRun.task_id == run.task_id,
            TaskRun.id != run.id,
            TaskRun.status == RunStatus.COMPLETED.value,
            TaskRun.finished_at.is_not(None),
            TaskRun.finished_at < run.finished_at,
        )
        .order_by(TaskRun.finished_at.desc())
        .limit(1)
    )


def _sources(db: Session, run_id: uuid.UUID) -> list[run_diff.SourceRow]:
    rows = db.scalars(
        select(CapturedSource).where(
            CapturedSource.run_id == run_id,
            CapturedSource.status == SourceStatus.CAPTURED.value,
            CapturedSource.citation_number.is_not(None),
        )
    ).all()
    return [
        run_diff.SourceRow(r.citation_number or 0, r.url, r.final_url, r.title, r.content_hash)
        for r in rows
    ]


def _claims(db: Session, run_id: uuid.UUID) -> list[run_diff.ClaimRow]:
    rows = db.scalars(
        select(ExtractedClaim).where(
            ExtractedClaim.run_id == run_id,
            ExtractedClaim.status == ClaimStatus.SUPPORTED.value,
        )
    ).all()
    return [
        run_diff.ClaimRow(r.entity_name, r.field_name, r.value, r.citation_number) for r in rows
    ]


def compute_diff(db: Session, run_id: uuid.UUID, previous_id: uuid.UUID) -> dict[str, Any]:
    return run_diff.compute(
        _sources(db, run_id),
        _sources(db, previous_id),
        _claims(db, run_id),
        _claims(db, previous_id),
    )


def _summarize(
    ai: AIService, settings: Settings, owner_id: uuid.UUID, diff: dict[str, Any]
) -> tuple[str, Any, str] | None:
    """(markdown, AI result, prompt version), or None when there is no usable summary."""
    latest, previous = run_diff.cited_ids(diff)
    violations: list[dict[str, str]] = []
    for _ in range(MAX_ATTEMPTS):
        prompt = build_change_prompt(diff=diff, violations=violations or None)
        try:
            result = ai.complete_structured(
                owner_id=owner_id,
                schema=ChangeSummary,
                messages=prompt.messages,
                role=ModelRole.SUMMARIZER,
                max_output_tokens=1_000,
                temperature=0.2,
                timeout_seconds=settings.ai_step_timeout_seconds,
            )
        except Exception:  # no model, provider down, invalid output: keep the plain diff
            logger.info("change summary skipped: the model call failed", exc_info=True)
            return None
        draft: ChangeSummary = result.data
        lines = [draft.headline, *draft.bullets]
        found = check_change_summary([" ".join(x.split()) for x in lines], latest, previous)
        if not found:
            return to_markdown(draft), result, prompt.prompt_version
        violations = [{"code": v.code, "detail": v.detail} for v in found]
        logger.info("change summary rejected by the change guard: %s", violations)
    return None


def generate(db: Session, ai: AIService, settings: Settings, run_id: uuid.UUID) -> bool:
    """Store what changed since the previous completed run. Returns True when a row was
    written. Commits; never raises for a missing previous run."""
    run = db.get(TaskRun, run_id)
    if run is None or run.status != RunStatus.COMPLETED.value:
        db.rollback()
        return False
    if db.get(RunChange, run_id) is not None:
        db.rollback()
        return False
    previous = previous_completed_run(db, run)
    if previous is None:
        db.rollback()
        return False
    owner_id, previous_id = run.owner_id, previous.id
    diff = compute_diff(db, run_id, previous_id)
    db.rollback()  # no transaction is held open during the model call

    summary = None if run_diff.is_empty(diff) else _summarize(ai, settings, owner_id, diff)
    row = RunChange(run_id=run_id, previous_run_id=previous_id, owner_id=owner_id, diff=diff)
    if summary is not None:
        markdown, result, version = summary
        row.summary_markdown = markdown
        row.prompt_version = version
        row.call_id = result.call_id
        row.provider_name = result.provider_name
        row.model_identifier = result.model_identifier
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()  # another worker wrote it first, or the backstop refused the summary
        logger.warning("run change not stored", extra={"run_id": str(run_id)}, exc_info=True)
        return False
    return True


def _source_refs(db: Session, run_id: uuid.UUID, prefix: str) -> dict[str, dict[str, str]]:
    return {
        f"{prefix}{n}": {
            "url": ref.final_url or ref.url,
            "title": report_service.safe_title(ref.title, ref.url),
        }
        for n, ref in report_service.captured_map(db, run_id).items()
    }


def get_changes(db: Session, owner_id: uuid.UUID, run_id: uuid.UUID) -> dict[str, Any]:
    run = get_owned_run(db, owner_id, run_id)
    stored = db.get(RunChange, run.id)
    previous: TaskRun | None
    if stored is not None:
        previous = db.get(TaskRun, stored.previous_run_id)
    elif run.status == RunStatus.COMPLETED.value:
        previous = previous_completed_run(db, run)
    else:
        previous = None
    if previous is None:
        db.rollback()
        raise NotFoundError(
            "There is no earlier completed run to compare with.", code="NO_PREVIOUS_RUN"
        )
    previous_out = {"id": previous.id, "finished_at": previous.finished_at}
    if stored is not None:
        diff, summary, model = stored.diff, stored.summary_markdown, stored.model_identifier
    else:
        diff, summary, model = compute_diff(db, run.id, previous.id), None, None
    latest_ids, previous_ids = run_diff.cited_ids(diff)
    sources = {k: v for k, v in _source_refs(db, run.id, "S").items() if int(k[1:]) in latest_ids}
    previous_sources = {
        k: v for k, v in _source_refs(db, previous.id, "P").items() if int(k[1:]) in previous_ids
    }
    return {
        "run_id": run.id,
        "previous_run": previous_out,
        "counts": diff["counts"],
        "diff": diff,
        "summary_markdown": summary,
        "model_identifier": model,
        "sources": sources,
        "previous_sources": previous_sources,
    }
