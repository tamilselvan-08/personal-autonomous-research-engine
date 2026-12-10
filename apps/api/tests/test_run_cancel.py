"""Cancelling runs on real PostgreSQL: the endpoint, the task lifecycle, schedules, the SSE
stream, and a running worker that stops (and saves nothing more) once its run is cancelled."""

import asyncio
import time
import uuid
from typing import Any

import pytest
from sqlalchemy import func, select

from app.api.v1.routes import runs as run_routes
from app.domain.task_state import can_transition
from app.fetch.fetcher import FetchOutcome
from app.jobs import runs
from app.models import AuditEvent, CapturedSource, Report, ResearchTask, TaskRun, TaskStatus
from app.models.enums import RunTrigger, SourceStatus
from app.services import run_service, schedule_service, source_service
from app.services.run_service import LeaseLostError, RunCancelledError, utcnow
from app.services.source_service import SourceHit
from tests.ai_helpers import API
from tests.run_fakes import FakeFetcher, FakeSearcher
from tests.test_runs_api import _events
from tests.test_schedules import _make_due
from tests.test_task_runs import _create, _ctx, _state


@pytest.fixture
def sent(app) -> list[uuid.UUID]:  # type: ignore[no-untyped-def]
    """Replace Redis: record the runs whose job message would have been sent."""
    calls: list[uuid.UUID] = []

    async def send(settings, run) -> str:  # type: ignore[no-untyped-def]
        calls.append(run.id)
        return f"run:{run.id}:{run.attempt}"

    app.dependency_overrides[run_routes.get_job_sender] = lambda: send
    yield calls
    app.dependency_overrides.pop(run_routes.get_job_sender, None)


def _cancel(client, run_id) -> Any:  # type: ignore[no-untyped-def]
    return client.post(f"{API}/runs/{run_id}/cancel")


def _audit(factory, run_id) -> list[AuditEvent]:  # type: ignore[no-untyped-def]
    with factory() as db:
        return list(
            db.scalars(
                select(AuditEvent).where(
                    AuditEvent.entity_id == run_id, AuditEvent.action == "run.cancelled"
                )
            )
        )


def _claim(factory, settings, run_id, worker: str = "w1") -> TaskRun:  # type: ignore[no-untyped-def]
    with factory() as db:
        run = run_service.claim_run(db, settings, run_id, worker)
        assert run is not None
        return run


# --- queued runs ---------------------------------------------------------------------------------


def test_cancel_a_queued_run(approved, auth_client, factory, settings) -> None:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)
    response = _cancel(auth_client, run.id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "cancelled" and body["finished_at"] is not None

    stored, task_status = _state(factory, run.id)
    assert stored.status == "cancelled" and stored.lease_owner is None
    assert task_status is TaskStatus.CANCELLED
    [event] = _audit(factory, run.id)
    assert event.data["from_status"] == "queued"

    # The job message still in Redis finds the run cancelled and does nothing.
    assert asyncio.run(runs.execute_run(_ctx(factory, settings), str(run.id))) == "skipped"
    assert _state(factory, run.id)[0].status == "cancelled"


def test_a_cancelled_task_can_run_again(approved, auth_client, sent, factory, settings) -> None:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)
    assert _cancel(auth_client, run.id).status_code == 200
    assert can_transition(TaskStatus.CANCELLED, TaskStatus.QUEUED)

    eligibility = auth_client.get(f"{API}/tasks/{approved['task']['id']}/runs").status_code
    assert eligibility == 200
    again = auth_client.post(f"{API}/tasks/{approved['task']['id']}/runs")
    assert again.status_code == 202, again.text
    assert again.json()["status"] == "queued" and sent == [uuid.UUID(again.json()["id"])]
    assert _state(factory, again.json()["id"])[1] is TaskStatus.QUEUED


def test_cancel_is_idempotent_and_finished_runs_conflict(
    approved, auth_client, factory, settings
) -> None:  # type: ignore[no-untyped-def]
    cancelled = _create(factory, settings, approved)
    assert _cancel(auth_client, cancelled.id).status_code == 200
    again = _cancel(auth_client, cancelled.id)
    assert again.status_code == 200 and again.json()["status"] == "cancelled"
    assert len(_audit(factory, cancelled.id)) == 1  # nothing changed the second time

    done = _create(factory, settings, approved)
    _claim(factory, settings, done.id)
    with factory() as db:
        run_service.complete_run(db, done.id, "w1")
    response = _cancel(auth_client, done.id)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "RUN_NOT_CANCELLABLE"
    stored, task_status = _state(factory, done.id)
    assert stored.status == "completed" and task_status is TaskStatus.COMPLETED


def test_only_the_owner_can_cancel_and_csrf_is_required(
    approved, auth_client, other_client, factory, settings
) -> None:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)
    assert _cancel(other_client, run.id).status_code == 404
    assert _cancel(auth_client, uuid.uuid4()).status_code == 404
    no_csrf = auth_client.post(f"{API}/runs/{run.id}/cancel", headers={"X-PARE-CSRF": "0"})
    assert no_csrf.status_code == 403
    assert _state(factory, run.id)[0].status == "queued"


# --- running runs --------------------------------------------------------------------------------


def test_a_cancelled_running_run_rejects_every_worker_write(
    approved, auth_client, factory, settings
) -> None:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)
    _claim(factory, settings, run.id)
    assert _cancel(auth_client, run.id).json()["status"] == "cancelled"
    assert _state(factory, run.id)[1] is TaskStatus.CANCELLED
    assert _audit(factory, run.id)[0].data["from_status"] == "running"

    outcome = FetchOutcome(SourceStatus.FAILED, "https://late.example.com/", reason="HTTP_500")
    with factory() as db:
        assert run_service.is_cancelled(db, run.id)
        with pytest.raises(RunCancelledError):
            run_service.heartbeat(db, settings, run.id, "w1")
        with pytest.raises(RunCancelledError):
            run_service.save_checkpoint(db, settings, run.id, "w1", "search", {})
        with pytest.raises(RunCancelledError):
            source_service.record_source(db, run.id, "w1", outcome, SourceHit(outcome.url))
        with pytest.raises(RunCancelledError):
            run_service.complete_run(db, run.id, "w1")  # cancel won the race
        # Still a LeaseLostError, so every existing "stop working" path handles it.
        assert issubclass(RunCancelledError, LeaseLostError)
    assert _state(factory, run.id)[0].status == "cancelled"


def test_worker_stops_mid_fetch_when_the_run_is_cancelled(
    approved, auth_client, factory, settings
) -> None:  # type: ignore[no-untyped-def]
    """The page load in progress is interrupted; nothing is saved after the cancel."""
    run = _create(factory, settings, approved)
    fast = settings.model_copy(update={"run_cancel_check_seconds": 0.5})
    started = asyncio.Event()

    class SlowFetcher(FakeFetcher):
        async def fetch(self, url: str) -> FetchOutcome:
            if self.calls:  # the second page hangs until the cancel interrupts it
                self.calls.append(url)
                started.set()
                await asyncio.sleep(60)
            return await super().fetch(url)

    fetcher = SlowFetcher()

    async def scenario() -> str:
        work = asyncio.create_task(
            runs.execute_run(
                _ctx(factory, fast, searcher=FakeSearcher(per_query=3), fetcher=fetcher),
                str(run.id),
            )
        )
        await asyncio.wait_for(started.wait(), 10)
        # The user cancels from the API while the worker waits on the page.
        response = await asyncio.to_thread(_cancel, auth_client, run.id)
        assert response.status_code == 200
        return await asyncio.wait_for(work, 10)

    began = time.monotonic()
    assert asyncio.run(scenario()) == "cancelled"
    assert time.monotonic() - began < 10

    stored, task_status = _state(factory, run.id)
    assert stored.status == "cancelled" and task_status is TaskStatus.CANCELLED
    with factory() as db:
        urls = list(db.scalars(select(CapturedSource.url).where(CapturedSource.run_id == run.id)))
        assert urls == [fetcher.calls[0]]  # only the page read before the cancel
        assert (
            db.scalar(select(func.count()).select_from(Report).where(Report.run_id == run.id)) == 0
        )


def test_cancel_after_completion_conflicts(approved, auth_client, factory, settings) -> None:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)
    assert asyncio.run(runs.execute_run(_ctx(factory, settings), str(run.id))) == "completed"
    assert _cancel(auth_client, run.id).status_code == 409


# --- schedules and the live stream ---------------------------------------------------------------


def test_cancelled_scheduled_run_counts_and_the_schedule_continues(
    approved, auth_client, factory, settings
) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    assert (
        auth_client.put(
            f"{API}/tasks/{task_id}/schedule", json={"interval_minutes": 60, "max_runs": 3}
        ).status_code
        == 200
    )
    _make_due(factory, task_id)
    with factory() as db:
        assert schedule_service.enqueue_due_schedules(db, settings).queued == 1
    with factory() as db:
        first = db.scalar(select(TaskRun).where(TaskRun.task_id == uuid.UUID(task_id)))
    assert first.trigger == RunTrigger.SCHEDULE.value

    assert _cancel(auth_client, first.id).status_code == 200
    with factory() as db:
        task = db.get(ResearchTask, uuid.UUID(task_id))
        assert task.runs_completed == 1 and task.status is TaskStatus.CANCELLED
        assert task.schedule_interval_minutes == 60  # cancelling a run keeps the schedule

    _make_due(factory, task_id, utcnow())
    with factory() as db:
        assert schedule_service.enqueue_due_schedules(db, settings).queued == 1
    with factory() as db:
        statuses = sorted(
            db.scalars(select(TaskRun.status).where(TaskRun.task_id == uuid.UUID(task_id)))
        )
    assert statuses == ["cancelled", "queued"]


def test_events_for_a_cancelled_run_end_with_the_cancelled_snapshot(
    approved, auth_client, factory, settings
) -> None:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)
    assert _cancel(auth_client, run.id).status_code == 200
    response = auth_client.get(f"{API}/runs/{run.id}/events")
    assert response.status_code == 200
    events = _events(response.text)
    assert [name for name, _ in events] == ["run"]
    assert events[0][1]["status"] == "cancelled"
    assert run_routes._streams == {}
