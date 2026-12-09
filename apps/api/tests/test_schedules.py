"""Recurring schedules on real PostgreSQL: the schedule endpoints and the sweeper that queues
scheduled runs (``schedule_service.enqueue_due_schedules`` inside the worker's ``sweep``)."""

import asyncio
import threading
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select, text, update

from app.jobs import runs
from app.models import AuditEvent, ResearchTask, TaskRun
from app.models.enums import RunTrigger
from app.services import run_service, schedule_service
from app.services.run_service import utcnow
from tests.ai_helpers import API
from tests.test_task_runs import _ctx


def _put(client, task_id: str, **body):  # type: ignore[no-untyped-def]
    return client.put(f"{API}/tasks/{task_id}/schedule", json=body)


def _task(factory, task_id: str) -> ResearchTask:  # type: ignore[no-untyped-def]
    with factory() as db:
        return db.get(ResearchTask, uuid.UUID(task_id))


def _runs(factory, task_id: str) -> list[TaskRun]:  # type: ignore[no-untyped-def]
    with factory() as db:
        return list(
            db.scalars(
                select(TaskRun)
                .where(TaskRun.task_id == uuid.UUID(task_id))
                .order_by(TaskRun.created_at)
            )
        )


def _make_due(factory, task_id: str, when: datetime | None = None) -> None:  # type: ignore[no-untyped-def]
    with factory() as db:
        db.execute(
            update(ResearchTask)
            .where(ResearchTask.id == uuid.UUID(task_id))
            .values(next_run_at=when or utcnow() - timedelta(seconds=1))
        )
        db.commit()


def _sweep_schedules(factory, settings, now: datetime | None = None):  # type: ignore[no-untyped-def]
    with factory() as db:
        return schedule_service.enqueue_due_schedules(db, settings, now)


def _finish(factory, settings, run_id, *, fail: bool = False) -> None:  # type: ignore[no-untyped-def]
    with factory() as db:
        assert run_service.claim_run(db, settings, run_id, "w1") is not None
    with factory() as db:
        if fail:
            run_service.fail_run(
                db, settings, run_id, "w1", code="BOOM", message="boom", retryable=False
            )
        else:
            run_service.complete_run(db, run_id, "w1")


def _stop_events(factory, task_id: str) -> list[dict]:  # type: ignore[no-untyped-def]
    with factory() as db:
        return [
            e.data
            for e in db.scalars(
                select(AuditEvent).where(
                    AuditEvent.entity_id == uuid.UUID(task_id),
                    AuditEvent.action == "task.schedule_stopped",
                )
            )
        ]


# --- the endpoints -------------------------------------------------------------------------------


def test_set_and_clear_schedule(approved, auth_client) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    before = utcnow()
    response = _put(auth_client, task_id, interval_minutes=60, max_runs=3)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["schedule_interval_minutes"] == 60 and body["max_runs"] == 3
    assert body["runs_completed"] == 0
    next_run = datetime.fromisoformat(body["next_run_at"])
    assert before + timedelta(minutes=59) < next_run < utcnow() + timedelta(minutes=61)
    assert auth_client.get(f"{API}/tasks/{task_id}").json()["schedule_interval_minutes"] == 60

    start = (utcnow() + timedelta(days=1)).replace(microsecond=0)
    body = _put(auth_client, task_id, interval_minutes=15, start_at=start.isoformat()).json()
    assert datetime.fromisoformat(body["next_run_at"]) == start and body["max_runs"] is None

    cleared = auth_client.delete(f"{API}/tasks/{task_id}/schedule")
    assert cleared.status_code == 200
    assert cleared.json()["schedule_interval_minutes"] is None
    assert cleared.json()["next_run_at"] is None


@pytest.mark.parametrize(
    "body",
    [
        {"interval_minutes": 14},
        {"interval_minutes": 60, "max_runs": 0},
        {"interval_minutes": 60, "start_at": "2027-01-01T09:00:00"},  # no timezone
        {"interval_minutes": 60, "unexpected": True},
        {},
    ],
)
def test_invalid_schedule_is_rejected(approved, auth_client, body) -> None:  # type: ignore[no-untyped-def]
    assert _put(auth_client, approved["task"]["id"], **body).status_code == 422


def test_schedule_needs_an_approved_plan(auth_client) -> None:  # type: ignore[no-untyped-def]
    task = auth_client.post(
        f"{API}/tasks", json={"title": "Draft", "objective": "A draft objective for testing."}
    ).json()
    response = _put(auth_client, task["id"], interval_minutes=60)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "TASK_NOT_ELIGIBLE"


def test_other_users_cannot_schedule(approved, other_client) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    assert _put(other_client, task_id, interval_minutes=60).status_code == 404
    assert other_client.delete(f"{API}/tasks/{task_id}/schedule").status_code == 404


def test_schedule_requires_csrf(approved, auth_client) -> None:  # type: ignore[no-untyped-def]
    response = auth_client.put(
        f"{API}/tasks/{approved['task']['id']}/schedule",
        json={"interval_minutes": 60},
        headers={"X-PARE-CSRF": "0"},
    )
    assert response.status_code == 403


# --- the sweeper ---------------------------------------------------------------------------------


def test_sweep_queues_a_due_scheduled_run_and_sends_it(
    approved, auth_client, factory, settings
) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    start = utcnow() - timedelta(minutes=1)
    _put(auth_client, task_id, interval_minutes=60, start_at=start.isoformat())
    ctx = _ctx(factory, settings)
    result = asyncio.run(runs.sweep(ctx))
    assert result["scheduled"] == 1 and result["enqueued"] == 1
    (run,) = _runs(factory, task_id)
    assert run.trigger == RunTrigger.SCHEDULE.value and run.status == "queued"
    assert ctx["redis"].jobs == [("execute_run", str(run.id), f"run:{run.id}:0")]
    assert _task(factory, task_id).next_run_at == start + timedelta(minutes=60)
    # Same slot, next sweep: nothing new.
    assert asyncio.run(runs.sweep(ctx))["scheduled"] == 0
    assert len(_runs(factory, task_id)) == 1


def test_task_not_due_is_left_alone(approved, auth_client, factory, settings) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    _put(auth_client, task_id, interval_minutes=60)
    assert _sweep_schedules(factory, settings) == schedule_service.ScheduleResult()
    assert _runs(factory, task_id) == []


def test_active_run_skips_the_slot(approved, auth_client, factory, settings) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    _put(auth_client, task_id, interval_minutes=30)
    with factory() as db:
        manual = run_service.create_run(
            db, settings, _task(factory, task_id).owner_id, uuid.UUID(task_id)
        )
    _make_due(factory, task_id)
    result = _sweep_schedules(factory, settings)
    assert result == schedule_service.ScheduleResult(skipped=1)
    assert [r.id for r in _runs(factory, task_id)] == [manual.id]  # runs never stack
    assert _task(factory, task_id).next_run_at > utcnow()  # the slot was used up


def test_downtime_queues_one_run_not_a_burst(approved, auth_client, factory, settings) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    _put(auth_client, task_id, interval_minutes=60)
    now = utcnow()
    _make_due(factory, task_id, now - timedelta(days=10, minutes=5))
    assert _sweep_schedules(factory, settings, now).queued == 1
    next_run = _task(factory, task_id).next_run_at
    assert now < next_run <= now + timedelta(minutes=60)
    assert _sweep_schedules(factory, settings, now).queued == 0
    assert len(_runs(factory, task_id)) == 1


def test_next_slot_stays_on_the_grid() -> None:
    start = datetime(2026, 12, 1, 9, 0, tzinfo=utcnow().tzinfo)
    assert schedule_service.next_slot(start, 60, start) == start + timedelta(hours=1)
    assert schedule_service.next_slot(
        start, 60, start + timedelta(hours=5, minutes=30)
    ) == start + timedelta(hours=6)
    later = start + timedelta(hours=2)
    assert schedule_service.next_slot(later, 60, start) == later  # not due: unchanged


def test_max_runs_counts_completed_and_failed_scheduled_runs(
    approved, auth_client, factory, settings
) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    _put(auth_client, task_id, interval_minutes=15, max_runs=2)

    _make_due(factory, task_id)
    assert _sweep_schedules(factory, settings).queued == 1
    _finish(factory, settings, _runs(factory, task_id)[-1].id)
    assert _task(factory, task_id).runs_completed == 1

    # A manual run doesn't count toward max_runs.
    with factory() as db:
        manual = run_service.create_run(
            db, settings, _task(factory, task_id).owner_id, uuid.UUID(task_id)
        )
    _finish(factory, settings, manual.id)
    assert _task(factory, task_id).runs_completed == 1

    _make_due(factory, task_id)
    assert _sweep_schedules(factory, settings).queued == 1
    _finish(factory, settings, _runs(factory, task_id)[-1].id, fail=True)  # failed counts too
    assert _task(factory, task_id).runs_completed == 2

    _make_due(factory, task_id)
    assert _sweep_schedules(factory, settings) == schedule_service.ScheduleResult(stopped=1)
    task = _task(factory, task_id)
    assert task.schedule_interval_minutes is None and task.next_run_at is None
    assert len(_runs(factory, task_id)) == 3
    assert _stop_events(factory, task_id) == [{"reason": "MAX_RUNS_REACHED", "runs_completed": 2}]


def test_retried_scheduled_run_counts_once(approved, auth_client, factory, settings) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    _put(auth_client, task_id, interval_minutes=15)
    _make_due(factory, task_id)
    _sweep_schedules(factory, settings)
    run_id = _runs(factory, task_id)[0].id
    with factory() as db:
        run_service.claim_run(db, settings, run_id, "w1")
    with factory() as db:  # a retryable failure: queued again, not counted
        assert run_service.fail_run(
            db, settings, run_id, "w1", code="X", message="x", retryable=True
        )
    assert _task(factory, task_id).runs_completed == 0


def test_revoked_approval_stops_the_schedule(approved, auth_client, factory, settings) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    _put(auth_client, task_id, interval_minutes=60)
    revoked = auth_client.post(
        f"{API}/research-plans/{approved['plan']['id']}/revoke-approval",
        json={"approval_id": approved["approval"]["id"], "confirm": True},
    )
    assert revoked.status_code == 200, revoked.text
    _make_due(factory, task_id)
    assert _sweep_schedules(factory, settings) == schedule_service.ScheduleResult(stopped=1)
    assert _runs(factory, task_id) == []
    assert _task(factory, task_id).next_run_at is None
    (event,) = _stop_events(factory, task_id)
    assert event["reason"] == "TASK_NOT_ELIGIBLE" and event["reasons"]


def test_locked_task_is_skipped_by_another_sweeper(
    approved, auth_client, factory, settings
) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    _put(auth_client, task_id, interval_minutes=60)
    _make_due(factory, task_id)
    with factory() as holder:
        holder.execute(
            text("SELECT id FROM research_tasks WHERE id = :id FOR UPDATE"), {"id": task_id}
        )
        assert _sweep_schedules(factory, settings) == schedule_service.ScheduleResult()
        holder.rollback()
    assert _sweep_schedules(factory, settings).queued == 1


def test_concurrent_sweeps_queue_exactly_one_run(approved, auth_client, factory, settings) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    _put(auth_client, task_id, interval_minutes=60)
    _make_due(factory, task_id)
    barrier = threading.Barrier(4)
    results: list[schedule_service.ScheduleResult] = []

    def sweep() -> None:
        barrier.wait()
        results.append(_sweep_schedules(factory, settings))

    threads = [threading.Thread(target=sweep) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(r.queued for r in results) == 1
    with factory() as db:
        count = db.scalar(select(func.count()).where(TaskRun.task_id == uuid.UUID(task_id)))
    assert count == 1


def test_scheduled_run_executes_end_to_end(approved, auth_client, factory, settings) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    _put(auth_client, task_id, interval_minutes=15, max_runs=1)
    _make_due(factory, task_id)
    ctx = _ctx(factory, settings)
    asyncio.run(runs.sweep(ctx))
    (run,) = _runs(factory, task_id)
    assert asyncio.run(runs.execute_run(ctx, str(run.id))) == "completed"
    assert _task(factory, task_id).runs_completed == 1
    listed = auth_client.get(f"{API}/tasks/{task_id}/runs").json()
    assert listed["items"][0]["trigger"] == "schedule"
