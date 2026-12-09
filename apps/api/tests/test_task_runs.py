"""Task runs: PostgreSQL is the source of truth; Redis/ARQ only carries job messages.

The real planner (scripted model), review and approval flow produce an approved task. The
run service and the ARQ job functions are then called directly with a fake ARQ context, so
these tests need PostgreSQL but not Redis.
"""

import asyncio
import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

from app.core.errors import AppError
from app.jobs import runs
from app.models import ResearchTask, TaskRun, TaskStatus
from app.services import run_service
from app.services.run_service import LeaseLostError, utcnow
from tests.ai_helpers import API
from tests.conftest import OBJECTIVE
from tests.run_fakes import FakeAI, FakeFetcher, FakeSearcher


def _owner(factory, task_id: str) -> uuid.UUID:  # type: ignore[no-untyped-def]
    with factory() as db:
        return db.get(ResearchTask, uuid.UUID(task_id)).owner_id


def _create(factory, settings, approved) -> TaskRun:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    with factory() as db:
        return run_service.create_run(db, settings, _owner(factory, task_id), uuid.UUID(task_id))


def _state(factory, run_id) -> tuple[TaskRun, TaskStatus]:  # type: ignore[no-untyped-def]
    with factory() as db:
        run = db.get(TaskRun, run_id)
        return run, db.get(ResearchTask, run.task_id).status


def _expire_lease(factory, run_id) -> None:  # type: ignore[no-untyped-def]
    with factory() as db:
        db.execute(
            update(TaskRun)
            .where(TaskRun.id == run_id)
            .values(lease_expires_at=utcnow() - timedelta(seconds=1))
        )
        db.commit()


class FakeRedis:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, str, str | None]] = []

    async def enqueue_job(self, fn: str, *args: Any, _job_id=None, _defer_until=None):  # type: ignore[no-untyped-def]
        self.jobs.append((fn, args[0], _job_id))
        return object()


def _ctx(factory, settings, worker_id: str = "w1", **extra) -> dict:  # type: ignore[no-untyped-def]
    return {
        "settings": settings,
        "session_factory": factory,
        "worker_id": worker_id,
        "redis": FakeRedis(),
        "searcher": FakeSearcher(),
        "fetcher": FakeFetcher(),
        "ai": FakeAI(),
        **extra,
    }


# --- creating runs ----------------------------------------------------------------------------


def test_create_run_binds_the_approval_and_queues_the_task(approved, factory, settings) -> None:
    run = _create(factory, settings, approved)
    run, task_status = _state(factory, run.id)
    assert run.status == "queued" and task_status is TaskStatus.QUEUED
    assert str(run.approval_id) == approved["approval"]["id"]
    assert run.plan_version == 1 and run.content_hash == approved["plan"]["content_hash"]
    assert run.attempt == 0 and run.max_attempts == settings.run_max_attempts
    assert run.enqueued_at is None  # Redis is not touched by create_run


def test_task_without_approval_cannot_run(auth_client, factory, settings) -> None:
    task = auth_client.post(
        f"{API}/tasks", json={"title": "Bengaluru AI startups", "objective": OBJECTIVE}
    ).json()
    with factory() as db, pytest.raises(AppError) as raised:
        run_service.create_run(db, settings, _owner(factory, task["id"]), uuid.UUID(task["id"]))
    assert raised.value.code == "TASK_NOT_ELIGIBLE"
    with factory() as db:
        assert db.scalar(select(TaskRun)) is None


def test_revoked_approval_cannot_run(auth_client, approved, factory, settings) -> None:
    r = auth_client.post(
        f"{API}/research-plans/{approved['plan']['id']}/revoke-approval",
        json={"approval_id": approved["approval"]["id"], "confirm": True},
    )
    assert r.status_code == 200, r.text
    with factory() as db, pytest.raises(AppError) as raised:
        run_service.create_run(
            db, settings, _owner(factory, approved["task"]["id"]), uuid.UUID(approved["task"]["id"])
        )
    assert raised.value.code == "TASK_NOT_ELIGIBLE"


def test_only_one_active_run_per_task(approved, factory, settings) -> None:
    _create(factory, settings, approved)
    with pytest.raises(AppError) as raised:
        _create(factory, settings, approved)
    assert raised.value.code == "RUN_ALREADY_ACTIVE"


def test_revoking_approval_is_blocked_while_a_run_is_queued(
    auth_client, approved, factory, settings
) -> None:
    _create(factory, settings, approved)
    r = auth_client.post(
        f"{API}/research-plans/{approved['plan']['id']}/revoke-approval",
        json={"approval_id": approved["approval"]["id"], "confirm": True},
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "PLAN_IN_EXECUTION"


# --- executing runs ---------------------------------------------------------------------------


def test_execute_run_checkpoints_each_step_and_completes(approved, factory, settings) -> None:
    run = _create(factory, settings, approved)
    outcome = asyncio.run(runs.execute_run(_ctx(factory, settings), str(run.id)))
    assert outcome == "completed"
    run, task_status = _state(factory, run.id)
    assert run.status == "completed" and task_status is TaskStatus.COMPLETED
    assert run.attempt == 1 and run.lease_owner is None and run.finished_at is not None
    assert run.checkpoint["completed_steps"] == list(runs.STEPS)
    assert run.current_step == runs.STEPS[-1]


def test_duplicate_job_message_is_harmless(approved, factory, settings) -> None:
    run = _create(factory, settings, approved)
    ctx = _ctx(factory, settings)
    assert asyncio.run(runs.execute_run(ctx, str(run.id))) == "completed"
    assert asyncio.run(runs.execute_run(ctx, str(run.id))) == "skipped"
    assert _state(factory, run.id)[0].attempt == 1


def test_a_completed_task_can_run_again(approved, factory, settings) -> None:
    first = _create(factory, settings, approved)
    asyncio.run(runs.execute_run(_ctx(factory, settings), str(first.id)))
    second = _create(factory, settings, approved)
    assert second.id != first.id and _state(factory, second.id)[1] is TaskStatus.QUEUED


def test_failure_retries_with_backoff_then_fails(approved, factory, settings, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)

    # The finish step fails every time; search and fetch finish on the first attempt.
    async def broken_finish(ctx, plan, checkpoint, save, lost):  # type: ignore[no-untyped-def]
        raise RuntimeError("secret detail that must not be stored")

    searcher = FakeSearcher()
    ctx = _ctx(factory, settings, searcher=searcher)
    monkeypatch.setitem(runs.STEP_HANDLERS, "finish", broken_finish)
    assert asyncio.run(runs.execute_run(ctx, str(run.id))) == "retrying"
    retry, task_status = _state(factory, run.id)
    assert retry.status == "queued" and task_status is TaskStatus.QUEUED
    assert retry.attempt == 1 and retry.error_code == "RUN_STEP_FAILED"
    assert "secret detail" not in retry.error_message and "RuntimeError" in retry.error_message
    # Finished steps are kept for the next attempt.
    assert retry.checkpoint["completed_steps"] == ["search", "fetch", "extract", "format", "verify"]
    assert retry.scheduled_for > utcnow()  # backoff
    assert asyncio.run(runs.execute_run(ctx, str(run.id))) == "skipped"  # not due yet

    for attempt in range(2, settings.run_max_attempts + 1):
        with factory() as db:
            db.execute(update(TaskRun).where(TaskRun.id == run.id).values(scheduled_for=utcnow()))
            db.commit()
        outcome = asyncio.run(runs.execute_run(ctx, str(run.id)))
        assert outcome == ("failed" if attempt == settings.run_max_attempts else "retrying")
    final, task_status = _state(factory, run.id)
    assert final.status == "failed" and task_status is TaskStatus.FAILED
    assert final.attempt == settings.run_max_attempts and final.finished_at is not None
    assert len(searcher.calls) == 2  # resumed from the checkpoint, never searched again


# --- recovery -----------------------------------------------------------------------------------


def test_crashed_worker_run_is_recovered_and_resumes_from_its_checkpoint(
    approved, factory, settings
) -> None:
    run = _create(factory, settings, approved)
    now = utcnow()
    with factory() as db:
        assert run_service.claim_run(db, settings, run.id, "dead-worker", now) is not None
    with factory() as db:
        run_service.save_checkpoint(
            db, settings, run.id, "dead-worker", "search", {"completed_steps": ["search"]}, now
        )
    # The worker dies: no more heartbeats, and the lease runs out.
    _expire_lease(factory, run.id)
    with factory() as db:
        result = run_service.recover_runs(db, settings)
    assert result.requeued == 1 and result.failed == 0
    recovered, task_status = _state(factory, run.id)
    assert recovered.status == "queued" and task_status is TaskStatus.QUEUED
    assert recovered.error_code == "WORKER_LOST" and recovered.lease_owner is None
    assert recovered.attempt == 1 and recovered.checkpoint == {"completed_steps": ["search"]}

    searcher = FakeSearcher()
    ctx = _ctx(factory, settings, worker_id="w2", searcher=searcher)
    assert asyncio.run(runs.execute_run(ctx, str(run.id))) == "completed"
    assert searcher.calls == []  # "search" finished before the crash
    done, task_status = _state(factory, run.id)
    assert done.attempt == 2 and task_status is TaskStatus.COMPLETED
    assert done.error_code is None


def test_run_fails_when_workers_keep_dying(approved, factory, settings) -> None:
    run = _create(factory, settings, approved)
    now = utcnow()
    for attempt in range(1, settings.run_max_attempts + 1):
        with factory() as db:
            assert run_service.claim_run(db, settings, run.id, f"w{attempt}", now) is not None
        now += timedelta(seconds=settings.run_lease_seconds + 1)
        with factory() as db:
            run_service.recover_runs(db, settings, now)
    final, task_status = _state(factory, run.id)
    assert final.status == "failed" and final.error_code == "WORKER_LOST"
    assert task_status is TaskStatus.FAILED


def test_stale_worker_cannot_touch_a_run_taken_over(approved, factory, settings) -> None:
    run = _create(factory, settings, approved)
    now = utcnow()
    with factory() as db:
        run_service.claim_run(db, settings, run.id, "old", now)
    later = now + timedelta(seconds=settings.run_lease_seconds + 1)
    with factory() as db:
        run_service.recover_runs(db, settings, later)
    with factory() as db:
        assert run_service.claim_run(db, settings, run.id, "new", later) is not None
    for call in (
        lambda db: run_service.heartbeat(db, settings, run.id, "old", later),
        lambda db: run_service.save_checkpoint(db, settings, run.id, "old", "x", {}, later),
        lambda db: run_service.complete_run(db, run.id, "old", later),
        lambda db: run_service.fail_run(
            db, settings, run.id, "old", code="X", message="x", retryable=False, now=later
        ),
    ):
        with factory() as db, pytest.raises(LeaseLostError):
            call(db)
    assert _state(factory, run.id)[0].lease_owner == "new"


def test_lost_redis_jobs_are_sent_again_by_the_sweeper(approved, factory, settings) -> None:
    run = _create(factory, settings, approved)
    ctx = _ctx(factory, settings)
    first = asyncio.run(runs.sweep(ctx))
    assert first["enqueued"] == 1
    assert ctx["redis"].jobs == [("execute_run", str(run.id), f"run:{run.id}:0")]
    # Just sent: not sent again.
    assert asyncio.run(runs.sweep(ctx))["enqueued"] == 0
    # Redis restarted and lost it; after the re-send window the sweeper sends it again.
    with factory() as db:
        db.execute(
            update(TaskRun)
            .where(TaskRun.id == run.id)
            .values(
                enqueued_at=utcnow() - timedelta(seconds=settings.run_requeue_after_seconds + 1)
            )
        )
        db.commit()
    assert asyncio.run(runs.sweep(ctx))["enqueued"] == 1
    assert len(ctx["redis"].jobs) == 2
    # And the message, when it arrives, runs the job.
    assert asyncio.run(runs.execute_run(ctx, str(run.id))) == "completed"


def test_concurrent_claims_only_one_wins(approved, factory, settings) -> None:
    run = _create(factory, settings, approved)
    holder = factory()
    try:
        # Another worker is in the middle of claiming (row locked, not yet committed).
        holder.execute(text("SELECT id FROM task_runs WHERE id = :i FOR UPDATE"), {"i": run.id})
        with factory() as db:
            assert run_service.claim_run(db, settings, run.id, "w2") is None
    finally:
        holder.rollback()
        holder.close()
    with factory() as db:
        assert run_service.claim_run(db, settings, run.id, "w1") is not None
    with factory() as db:
        assert run_service.claim_run(db, settings, run.id, "w2") is None


# --- database guarantees ---------------------------------------------------------------------


def test_database_rejects_runs_that_do_not_match_the_approval(approved, factory, settings) -> None:
    owner = _owner(factory, approved["task"]["id"])
    base = {
        "owner_id": owner,
        "task_id": uuid.UUID(approved["task"]["id"]),
        "plan_id": uuid.UUID(approved["plan"]["id"]),
        "approval_id": uuid.UUID(approved["approval"]["id"]),
        "plan_version": 1,
        "content_hash": approved["plan"]["content_hash"],
        "status": "queued",
        "trigger": "manual",
        "max_attempts": 3,
        "checkpoint": {},
    }
    for bad in ({"content_hash": "b" * 64}, {"plan_version": 2}, {"status": "running"}):
        with factory() as db:
            db.add(TaskRun(**(base | bad)))
            with pytest.raises(DBAPIError):
                db.commit()
    with factory() as db:
        db.add(TaskRun(**base))
        db.commit()  # the exact approval is accepted
        db.add(TaskRun(**base))
        with pytest.raises(DBAPIError):
            db.commit()  # a second active run for the task


# --- CLI ----------------------------------------------------------------------------------------


def test_cli_run_task_inline_executes_the_run(approved, factory, capsys, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app import cli

    def fake_pipeline(ctx: dict) -> None:
        ctx.setdefault("searcher", FakeSearcher())
        ctx.setdefault("fetcher", FakeFetcher())
        ctx.setdefault("ai", FakeAI())

    monkeypatch.setattr(runs, "build_pipeline", fake_pipeline)

    assert cli.main(["run-task", approved["task"]["id"], "--inline"]) == 0
    out = capsys.readouterr().out
    assert "Outcome: completed. Run status: completed; task status: completed." in out
    with factory() as db:
        assert db.scalar(select(TaskRun)).status == "completed"


def test_cli_run_task_reports_ineligible_tasks(auth_client, capsys) -> None:  # type: ignore[no-untyped-def]
    from app import cli

    task = auth_client.post(
        f"{API}/tasks", json={"title": "Bengaluru AI startups", "objective": OBJECTIVE}
    ).json()
    assert cli.main(["run-task", task["id"], "--inline"]) == 1
    assert "TASK_NOT_ELIGIBLE" in capsys.readouterr().err
    assert cli.main(["run-task", "not-a-uuid"]) == 64
