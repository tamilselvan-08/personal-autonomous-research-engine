"""Task runs: PostgreSQL-backed state for executing an approved plan.

PostgreSQL is the source of truth. Redis/ARQ only delivers "work on run X" messages, so:

- every state change here is a short transaction on locked rows, and is safe to repeat
  (a duplicate or late job message finds the run no longer ``queued`` and does nothing);
- a worker owns a ``running`` run only while its lease is valid, and heartbeats extend it;
- the sweeper (``recover_runs`` + ``runs_needing_enqueue``) re-queues runs whose worker
  disappeared and re-sends job messages that Redis lost.

Task status follows the run through ``task_service.transition`` (state machine + audit):
approved/completed/failed -> queued -> running -> completed | failed, and running -> queued
for a retry or recovery.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.models import ResearchTask, TaskRun, TaskStatus
from app.models.enums import RunStatus, RunTrigger
from app.schemas.plan import EligibilityOut
from app.services import audit_service, task_service
from app.services.execution_eligibility import check_execution_eligibility

ACTIVE_RUN_STATUSES = (RunStatus.QUEUED.value, RunStatus.RUNNING.value)
# A finished task may be run again; its approval is checked again.
RERUNNABLE_TASK_STATUSES = (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED)
ERROR_MESSAGE_MAX = 1000
# Task statuses a cancelled run moves the task out of (to CANCELLED).
_CANCELLABLE_TASK_STATUSES = (TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.PAUSED)


class LeaseLostError(Exception):
    """The worker no longer owns this run (lease expired or taken over). Stop working on it."""


class RunCancelledError(LeaseLostError):
    """The user cancelled the run. The worker stops; nothing more is saved for it."""


@dataclass(frozen=True)
class EnqueueRequest:
    run_id: uuid.UUID
    job_id: str
    defer_until: datetime | None


@dataclass(frozen=True)
class RecoveryResult:
    requeued: int = 0
    failed: int = 0


def utcnow() -> datetime:
    return datetime.now(UTC)


def job_id_for(run: TaskRun) -> str:
    """ARQ job id: one per attempt, so ARQ ignores a duplicate message for the same attempt."""
    return f"run:{run.id}:{run.attempt}"


def _lock_task(db: Session, task_id: uuid.UUID) -> ResearchTask:
    return db.scalars(
        select(ResearchTask).where(ResearchTask.id == task_id).with_for_update(of=ResearchTask)
    ).one()


def _active_run(db: Session, task_id: uuid.UUID) -> TaskRun | None:
    return db.scalar(
        select(TaskRun).where(TaskRun.task_id == task_id, TaskRun.status.in_(ACTIVE_RUN_STATUSES))
    )


def _already_active() -> ConflictError:
    return ConflictError(
        "This task already has a run that is queued or running.", code="RUN_ALREADY_ACTIVE"
    )


# --- creating a run -------------------------------------------------------------------------


def eligibility_for_run(db: Session, settings: Settings, task: ResearchTask) -> EligibilityOut:
    """Execution eligibility as a run sees it: a completed or failed task may run again from
    its still-active approval, so ``TASK_NOT_APPROVED`` doesn't block it."""
    eligibility = check_execution_eligibility(db, settings, task.owner_id, task.id)
    reasons = [
        r
        for r in eligibility.reasons
        if not (r.code == "TASK_NOT_APPROVED" and task.status in RERUNNABLE_TASK_STATUSES)
    ]
    ok = not reasons and eligibility.approval_id is not None and eligibility.plan_id is not None
    return eligibility.model_copy(update={"reasons": reasons, "eligible": ok})


def not_eligible_error(eligibility: EligibilityOut) -> AppError:
    return AppError(
        "This task can't be run: " + " ".join(r.message for r in eligibility.reasons),
        code="TASK_NOT_ELIGIBLE",
        status_code=409,
        details={"reasons": [r.model_dump() for r in eligibility.reasons]},
    )


def create_run(
    db: Session,
    settings: Settings,
    owner_id: uuid.UUID,
    task_id: uuid.UUID,
    *,
    trigger: RunTrigger = RunTrigger.MANUAL,
    scheduled_for: datetime | None = None,
    actor_id: uuid.UUID | None = None,
    commit: bool = True,
) -> TaskRun:
    """Queue a run of the task's approved plan. Does not touch Redis.

    The caller then sends the job message (``app.jobs.queue``); if that fails, the run stays
    ``queued`` and the worker's sweeper sends it later.

    With ``commit=False`` (the scheduler) nothing is committed or rolled back: the caller
    owns the transaction, including after an error.
    """
    task = db.scalar(
        select(ResearchTask)
        .where(ResearchTask.id == task_id, ResearchTask.owner_id == owner_id)
        .with_for_update(of=ResearchTask)
    )
    if task is None:
        raise NotFoundError("Research task not found.")
    if _active_run(db, task.id) is not None:
        if commit:
            db.rollback()
        raise _already_active()

    eligibility = eligibility_for_run(db, settings, task)
    if not eligibility.eligible or eligibility.plan_id is None or eligibility.approval_id is None:
        if commit:
            db.rollback()
        raise not_eligible_error(eligibility)

    run = TaskRun(
        owner_id=owner_id,
        task_id=task.id,
        plan_id=eligibility.plan_id,
        approval_id=eligibility.approval_id,
        plan_version=eligibility.plan_version,
        content_hash=eligibility.content_hash,
        status=RunStatus.QUEUED.value,
        trigger=trigger.value,
        scheduled_for=scheduled_for or utcnow(),
        attempt=0,
        max_attempts=settings.run_max_attempts,
        checkpoint={},
    )
    db.add(run)
    task_service.transition(
        db, task, TaskStatus.QUEUED, actor_id=actor_id, reason=f"run queued ({trigger.value})"
    )
    if not commit:
        db.flush()
        return run
    try:
        db.commit()
    except IntegrityError:
        # Another request queued a run at the same moment (one active run per task).
        db.rollback()
        raise _already_active() from None
    return run


def mark_enqueued(db: Session, run_id: uuid.UUID, job_id: str, now: datetime | None = None) -> bool:
    """Record that a job message was sent for this attempt. Commits."""
    run = db.scalar(select(TaskRun).where(TaskRun.id == run_id).with_for_update())
    if run is None or run.status != RunStatus.QUEUED.value or job_id_for(run) != job_id:
        db.rollback()
        return False
    run.enqueued_at = now or utcnow()
    run.arq_job_id = job_id
    db.commit()
    return True


# --- worker side ------------------------------------------------------------------------------


def claim_run(
    db: Session, settings: Settings, run_id: uuid.UUID, worker_id: str, now: datetime | None = None
) -> TaskRun | None:
    """Take the lease on a queued, due run. Commits.

    Returns None (and changes nothing) if the run is not queued, not due yet, or locked by
    another worker at this moment, so a duplicate job message is harmless.
    """
    now = now or utcnow()
    run = db.scalar(select(TaskRun).where(TaskRun.id == run_id).with_for_update(skip_locked=True))
    if run is None or run.status != RunStatus.QUEUED.value or run.scheduled_for > now:
        db.rollback()
        return None
    task = _lock_task(db, run.task_id)
    if task.status is not TaskStatus.QUEUED:
        # The task moved on without this run (e.g. it was cancelled): close the run.
        run.status = RunStatus.CANCELLED.value
        run.finished_at = now
        db.commit()
        return None
    run.status = RunStatus.RUNNING.value
    run.attempt += 1
    run.lease_owner = worker_id
    run.lease_expires_at = now + timedelta(seconds=settings.run_lease_seconds)
    run.heartbeat_at = now
    run.started_at = run.started_at or now
    task_service.transition(
        db, task, TaskStatus.RUNNING, actor_id=None, reason=f"run attempt {run.attempt} started"
    )
    db.commit()
    return run


def lock_owned_run(db: Session, run_id: uuid.UUID, worker_id: str, now: datetime) -> TaskRun:
    run = db.scalar(select(TaskRun).where(TaskRun.id == run_id).with_for_update())
    if run is not None and run.status == RunStatus.CANCELLED.value:
        db.rollback()
        raise RunCancelledError(f"run {run_id} was cancelled")
    if (
        run is None
        or run.status != RunStatus.RUNNING.value
        or run.lease_owner != worker_id
        or run.lease_expires_at is None
        or run.lease_expires_at < now
    ):
        db.rollback()
        raise LeaseLostError(f"worker {worker_id} no longer owns run {run_id}")
    return run


def heartbeat(
    db: Session, settings: Settings, run_id: uuid.UUID, worker_id: str, now: datetime | None = None
) -> None:
    """Extend the lease. Raises LeaseLostError if this worker no longer owns the run."""
    now = now or utcnow()
    run = lock_owned_run(db, run_id, worker_id, now)
    run.heartbeat_at = now
    run.lease_expires_at = now + timedelta(seconds=settings.run_lease_seconds)
    db.commit()


def save_checkpoint(
    db: Session,
    settings: Settings,
    run_id: uuid.UUID,
    worker_id: str,
    step: str,
    checkpoint: dict[str, Any],
    now: datetime | None = None,
) -> None:
    """Store resumable progress (and extend the lease). Commits."""
    now = now or utcnow()
    run = lock_owned_run(db, run_id, worker_id, now)
    run.current_step = step
    run.checkpoint = checkpoint
    run.checkpoint_at = now
    run.heartbeat_at = now
    run.lease_expires_at = now + timedelta(seconds=settings.run_lease_seconds)
    db.commit()


def _end_lease(run: TaskRun) -> None:
    run.lease_owner = None
    run.lease_expires_at = None


def complete_run(
    db: Session, run_id: uuid.UUID, worker_id: str, now: datetime | None = None
) -> None:
    now = now or utcnow()
    run = lock_owned_run(db, run_id, worker_id, now)
    task = _lock_task(db, run.task_id)
    run.status = RunStatus.COMPLETED.value
    run.finished_at = now
    run.error_code = None
    run.error_message = None
    _end_lease(run)
    _count_scheduled_run(run, task)
    task_service.transition(db, task, TaskStatus.COMPLETED, actor_id=None, reason="run completed")
    db.commit()


def is_cancelled(db: Session, run_id: uuid.UUID) -> bool:
    """Cheap read the worker polls between heartbeats (no lock, no write)."""
    status = db.scalar(select(TaskRun.status).where(TaskRun.id == run_id))
    db.rollback()
    return status == RunStatus.CANCELLED.value


def cancel_run(
    db: Session, owner_id: uuid.UUID, run_id: uuid.UUID, now: datetime | None = None
) -> TaskRun:
    """Cancel a queued or running run. Commits.

    Only the run's owner may cancel (404 otherwise). Cancelling twice is a no-op; a run that
    already completed or failed can't be cancelled (409 RUN_NOT_CANCELLABLE). Redis is not
    touched: a queued job message later finds the run cancelled and skips it, and a running
    worker sees it at its next check or write (``RunCancelledError``) and stops.
    """
    now = now or utcnow()
    run = db.scalar(
        select(TaskRun).where(TaskRun.id == run_id, TaskRun.owner_id == owner_id).with_for_update()
    )
    if run is None:
        db.rollback()
        raise NotFoundError("Run not found.")
    if run.status == RunStatus.CANCELLED.value:
        db.rollback()
        return run
    if run.status not in ACTIVE_RUN_STATUSES:
        db.rollback()
        raise ConflictError(
            "This run already finished and can't be cancelled.",
            code="RUN_NOT_CANCELLABLE",
            details={"status": run.status},
        )
    task = _lock_task(db, run.task_id)
    previous = run.status
    run.status = RunStatus.CANCELLED.value
    run.finished_at = now
    _end_lease(run)
    _count_scheduled_run(run, task)
    if task.status in _CANCELLABLE_TASK_STATUSES:
        task_service.transition(
            db, task, TaskStatus.CANCELLED, actor_id=owner_id, reason="run cancelled"
        )
    audit_service.record(
        db,
        actor_id=owner_id,
        action="run.cancelled",
        entity_type="task_run",
        entity_id=run.id,
        data={"task_id": str(task.id), "from_status": previous, "step": run.current_step},
    )
    db.commit()
    return run


def _count_scheduled_run(run: TaskRun, task: ResearchTask) -> None:
    """A scheduled run that ended (completed, cancelled or failed for good) counts toward
    max_runs."""
    if run.trigger == RunTrigger.SCHEDULE.value:
        task.runs_completed += 1


def _requeue_or_fail(
    db: Session,
    settings: Settings,
    run: TaskRun,
    task: ResearchTask,
    *,
    code: str,
    message: str,
    retryable: bool,
    now: datetime,
) -> bool:
    """Returns True if the run was queued again, False if it failed for good."""
    _end_lease(run)
    run.error_code = code
    run.error_message = message[:ERROR_MESSAGE_MAX]
    if retryable and run.attempt < run.max_attempts:
        run.status = RunStatus.QUEUED.value
        run.scheduled_for = now + timedelta(
            seconds=settings.run_retry_backoff_seconds * run.attempt
        )
        run.enqueued_at = None  # the sweeper sends the next attempt's message
        run.arq_job_id = None
        task_service.transition(
            db, task, TaskStatus.QUEUED, actor_id=None, reason=f"run retry ({code})"
        )
        return True
    run.status = RunStatus.FAILED.value
    run.finished_at = now
    _count_scheduled_run(run, task)
    task_service.transition(
        db, task, TaskStatus.FAILED, actor_id=None, reason=f"run failed ({code})"
    )
    return False


def fail_run(
    db: Session,
    settings: Settings,
    run_id: uuid.UUID,
    worker_id: str,
    *,
    code: str,
    message: str,
    retryable: bool,
    now: datetime | None = None,
) -> bool:
    """Record a failed attempt. Retries (with backoff) while attempts remain. Commits."""
    now = now or utcnow()
    run = lock_owned_run(db, run_id, worker_id, now)
    task = _lock_task(db, run.task_id)
    requeued = _requeue_or_fail(
        db, settings, run, task, code=code, message=message, retryable=retryable, now=now
    )
    db.commit()
    return requeued


# --- sweeper ----------------------------------------------------------------------------------


def recover_runs(db: Session, settings: Settings, now: datetime | None = None) -> RecoveryResult:
    """Runs whose worker lease expired (worker crashed, killed or partitioned) are queued
    again with their checkpoint, or failed with WORKER_LOST when no attempts remain. Commits.
    """
    now = now or utcnow()
    stale = db.scalars(
        select(TaskRun)
        .where(TaskRun.status == RunStatus.RUNNING.value, TaskRun.lease_expires_at < now)
        .order_by(TaskRun.lease_expires_at)
        .limit(100)
        .with_for_update(skip_locked=True)
    ).all()
    requeued = failed = 0
    for run in stale:
        task = _lock_task(db, run.task_id)
        if _requeue_or_fail(
            db,
            settings,
            run,
            task,
            code="WORKER_LOST",
            message="The worker stopped responding during this attempt.",
            retryable=True,
            now=now,
        ):
            run.scheduled_for = now  # no backoff: the worker, not the work, failed
            requeued += 1
        else:
            failed += 1
    db.commit()
    return RecoveryResult(requeued=requeued, failed=failed)


def runs_needing_enqueue(
    db: Session, settings: Settings, now: datetime | None = None, limit: int = 100
) -> list[EnqueueRequest]:
    """Queued runs whose job message was never sent, or was sent so long ago that Redis has
    probably lost it. Sending a message twice is harmless (claims are idempotent)."""
    now = now or utcnow()
    stale_before = now - timedelta(seconds=settings.run_requeue_after_seconds)
    runs = db.scalars(
        select(TaskRun)
        .where(
            TaskRun.status == RunStatus.QUEUED.value,
            or_(TaskRun.enqueued_at.is_(None), TaskRun.enqueued_at < stale_before),
        )
        .order_by(TaskRun.scheduled_for)
        .limit(limit)
    ).all()
    db.rollback()  # read-only
    return [
        EnqueueRequest(
            run_id=r.id,
            job_id=job_id_for(r),
            defer_until=r.scheduled_for if r.scheduled_for > now else None,
        )
        for r in runs
    ]
