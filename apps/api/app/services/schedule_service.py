"""Recurring task schedules (migrations 0007, 0010).

A task with ``schedule_interval_minutes`` gets a run queued whenever ``next_run_at`` has
passed. The worker's ``sweep`` cron calls :func:`enqueue_due_schedules` every 30 seconds;
everything is decided in PostgreSQL, so a lost Redis queue loses no schedule.

Rules:
- one task per transaction, locked with ``FOR UPDATE SKIP LOCKED``, so two sweepers never
  queue the same slot;
- runs never stack: if the task already has a queued or running run, the slot is skipped;
- after downtime only one run is queued, and ``next_run_at`` jumps past ``now``;
- the schedule stops (both columns cleared) when ``runs_completed`` reaches ``max_runs`` or
  the task can no longer run (for example, its approval was revoked). The user sets it again.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.models import ResearchTask
from app.models.enums import RunTrigger
from app.schemas.task import ScheduleIn
from app.services import audit_service, run_service

logger = logging.getLogger("pare.scheduler")


@dataclass(frozen=True)
class ScheduleResult:
    queued: int = 0
    skipped: int = 0
    stopped: int = 0


def next_slot(current: datetime, interval_minutes: int, now: datetime) -> datetime:
    """The first slot after ``now`` on the task's grid (no catch-up burst after downtime)."""
    step = timedelta(minutes=interval_minutes)
    if current > now:
        return current
    missed = (now - current) // step + 1
    return current + missed * step


def _stop(db: Session, task: ResearchTask, reason: str, details: dict | None = None) -> None:
    task.schedule_interval_minutes = None
    task.next_run_at = None
    task.schedule_paused_at = None
    audit_service.record(
        db,
        actor_id=None,
        action="task.schedule_stopped",
        entity_type="research_task",
        entity_id=task.id,
        data={"reason": reason, **(details or {})},
    )


def _process(db: Session, settings: Settings, task_id: uuid.UUID, now: datetime) -> str | None:
    """Handle one due task in its own transaction. Returns queued / skipped / stopped."""
    task = db.scalar(
        select(ResearchTask)
        .where(
            ResearchTask.id == task_id,
            ResearchTask.next_run_at.is_not(None),
            ResearchTask.next_run_at <= now,
            ResearchTask.schedule_paused_at.is_(None),
        )
        .with_for_update(of=ResearchTask, skip_locked=True)
    )
    if task is None or task.schedule_interval_minutes is None or task.next_run_at is None:
        db.rollback()  # another sweeper has it, or it was already handled
        return None
    if task.max_runs is not None and task.runs_completed >= task.max_runs:
        _stop(db, task, "MAX_RUNS_REACHED", {"runs_completed": task.runs_completed})
        db.commit()
        return "stopped"

    task.next_run_at = next_slot(task.next_run_at, task.schedule_interval_minutes, now)
    try:
        run_service.create_run(
            db,
            settings,
            task.owner_id,
            task.id,
            trigger=RunTrigger.SCHEDULE,
            scheduled_for=now,
            commit=False,
        )
    except AppError as exc:
        if exc.code == "RUN_ALREADY_ACTIVE":
            db.commit()  # keep the advanced next_run_at; runs never stack
            return "skipped"
        reasons = (exc.details or {}).get("reasons", [])
        _stop(db, task, exc.code, {"reasons": [r.get("code") for r in reasons]})
        db.commit()
        return "stopped"
    db.commit()
    return "queued"


def enqueue_due_schedules(
    db: Session, settings: Settings, now: datetime | None = None
) -> ScheduleResult:
    """Queue a run for every task whose schedule is due. Commits per task."""
    now = now or run_service.utcnow()
    due = db.scalars(
        select(ResearchTask.id)
        .where(
            ResearchTask.next_run_at.is_not(None),
            ResearchTask.next_run_at <= now,
            ResearchTask.schedule_paused_at.is_(None),
        )
        .order_by(ResearchTask.next_run_at)
        .limit(settings.schedule_batch_size)
    ).all()
    db.rollback()
    counts = {"queued": 0, "skipped": 0, "stopped": 0}
    for task_id in due:
        try:
            outcome = _process(db, settings, task_id, now)
        except Exception:
            db.rollback()
            logger.exception("schedule failed", extra={"task_id": str(task_id)})
            continue
        if outcome:
            counts[outcome] += 1
    return ScheduleResult(**counts)


# --- the user's side: set and clear a schedule ---------------------------------------------------


def _owned_for_update(db: Session, owner_id: uuid.UUID, task_id: uuid.UUID) -> ResearchTask:
    task = db.scalar(
        select(ResearchTask)
        .where(ResearchTask.id == task_id, ResearchTask.owner_id == owner_id)
        .with_for_update(of=ResearchTask)
    )
    if task is None:
        raise NotFoundError("Research task not found.")
    return task


def set_schedule(
    db: Session,
    settings: Settings,
    owner_id: uuid.UUID,
    task_id: uuid.UUID,
    data: ScheduleIn,
    now: datetime | None = None,
) -> ResearchTask:
    """Turn on (or replace) a task's schedule. The task must be able to run now. Commits."""
    now = now or run_service.utcnow()
    task = _owned_for_update(db, owner_id, task_id)
    eligibility = run_service.eligibility_for_run(db, settings, task)
    # A task that is queued or running right now is fine to schedule: only its plan matters.
    blocking = [r for r in eligibility.reasons if r.code != "TASK_NOT_APPROVED"]
    if blocking or eligibility.approval_id is None:
        db.rollback()
        raise run_service.not_eligible_error(
            eligibility.model_copy(update={"reasons": blocking or eligibility.reasons})
        )
    task.schedule_interval_minutes = data.interval_minutes
    task.next_run_at = data.start_at or now + timedelta(minutes=data.interval_minutes)
    task.max_runs = data.max_runs
    task.runs_completed = 0
    task.schedule_paused_at = None
    audit_service.record(
        db,
        actor_id=owner_id,
        action="task.schedule_set",
        entity_type="research_task",
        entity_id=task.id,
        data={"interval_minutes": data.interval_minutes, "max_runs": data.max_runs},
    )
    db.commit()
    return task


def clear_schedule(db: Session, owner_id: uuid.UUID, task_id: uuid.UUID) -> ResearchTask:
    task = _owned_for_update(db, owner_id, task_id)
    if task.schedule_interval_minutes is not None:
        task.schedule_interval_minutes = None
        task.next_run_at = None
        task.schedule_paused_at = None
        audit_service.record(
            db,
            actor_id=owner_id,
            action="task.schedule_cleared",
            entity_type="research_task",
            entity_id=task.id,
            data={},
        )
    db.commit()
    return task


def _scheduled_for_update(db: Session, owner_id: uuid.UUID, task_id: uuid.UUID) -> ResearchTask:
    task = _owned_for_update(db, owner_id, task_id)
    if task.schedule_interval_minutes is None:
        db.rollback()
        raise ConflictError("This research task has no schedule.", code="NO_SCHEDULE")
    return task


def pause_schedule(
    db: Session, owner_id: uuid.UUID, task_id: uuid.UUID, now: datetime | None = None
) -> ResearchTask:
    """Stop queuing scheduled runs, keeping the interval, max_runs and the run count."""
    task = _scheduled_for_update(db, owner_id, task_id)
    if task.schedule_paused_at is None:
        task.schedule_paused_at = now or run_service.utcnow()
        audit_service.record(
            db,
            actor_id=owner_id,
            action="task.schedule_paused",
            entity_type="research_task",
            entity_id=task.id,
            data={},
        )
    db.commit()
    return task


def resume_schedule(
    db: Session, owner_id: uuid.UUID, task_id: uuid.UUID, now: datetime | None = None
) -> ResearchTask:
    """Start the schedule again. The next run is one interval from now: a long pause never
    causes a burst of catch-up runs."""
    now = now or run_service.utcnow()
    task = _scheduled_for_update(db, owner_id, task_id)
    if task.schedule_paused_at is not None:
        task.schedule_paused_at = None
        task.next_run_at = now + timedelta(minutes=task.schedule_interval_minutes or 0)
        audit_service.record(
            db,
            actor_id=owner_id,
            action="task.schedule_resumed",
            entity_type="research_task",
            entity_id=task.id,
            data={"next_run_at": task.next_run_at.isoformat()},
        )
    db.commit()
    return task
