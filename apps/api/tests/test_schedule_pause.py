"""Pausing and resuming a recurring schedule (migration 0013) on real PostgreSQL."""

from datetime import datetime, timedelta

from sqlalchemy import text

from app.services.run_service import utcnow
from tests.ai_helpers import API
from tests.test_schedules import _make_due, _put, _runs, _sweep_schedules, _task


def _pause(client, task_id: str):  # type: ignore[no-untyped-def]
    return client.post(f"{API}/tasks/{task_id}/schedule/pause")


def _resume(client, task_id: str):  # type: ignore[no-untyped-def]
    return client.post(f"{API}/tasks/{task_id}/schedule/resume")


def test_a_paused_schedule_is_skipped_and_keeps_its_settings(  # type: ignore[no-untyped-def]
    approved, auth_client, factory, settings
) -> None:
    task_id = approved["task"]["id"]
    assert _put(auth_client, task_id, interval_minutes=60, max_runs=5).status_code == 200
    r = _pause(auth_client, task_id)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["schedule_paused_at"] is not None
    assert (body["schedule_interval_minutes"], body["max_runs"]) == (60, 5)

    _make_due(factory, task_id)
    _sweep_schedules(factory, settings)
    assert _runs(factory, task_id) == []  # nothing queued while paused

    # Pausing twice is a no-op.
    again = _pause(auth_client, task_id).json()["schedule_paused_at"]
    assert datetime.fromisoformat(again) == datetime.fromisoformat(body["schedule_paused_at"])


def test_resume_starts_one_interval_from_now(approved, auth_client, factory, settings) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    _put(auth_client, task_id, interval_minutes=60, max_runs=5)
    _pause(auth_client, task_id)
    _make_due(factory, task_id, utcnow() - timedelta(days=3))  # a long pause
    before = utcnow()
    r = _resume(auth_client, task_id)
    assert r.status_code == 200, r.text
    task = _task(factory, task_id)
    assert task.schedule_paused_at is None
    assert task.next_run_at is not None
    assert before + timedelta(minutes=59) < task.next_run_at <= utcnow() + timedelta(minutes=60)
    assert (task.schedule_interval_minutes, task.max_runs) == (60, 5)
    _sweep_schedules(factory, settings)
    assert _runs(factory, task_id) == []  # no catch-up burst
    with factory() as db:
        actions = (
            db.execute(
                text(
                    "SELECT action FROM audit_events WHERE action LIKE 'task.schedule_%' "
                    "ORDER BY created_at"
                )
            )
            .scalars()
            .all()
        )
    assert actions == ["task.schedule_set", "task.schedule_paused", "task.schedule_resumed"]


def test_setting_or_clearing_a_schedule_ends_the_pause(approved, auth_client, factory) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    _put(auth_client, task_id, interval_minutes=60)
    _pause(auth_client, task_id)
    assert _put(auth_client, task_id, interval_minutes=120).json()["schedule_paused_at"] is None
    _pause(auth_client, task_id)
    cleared = auth_client.delete(f"{API}/tasks/{task_id}/schedule").json()
    assert cleared["schedule_paused_at"] is None
    assert cleared["schedule_interval_minutes"] is None


def test_pause_needs_a_schedule_and_the_owner(approved, auth_client, other_client) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    r = _pause(auth_client, task_id)
    assert r.status_code == 409 and r.json()["error"]["code"] == "NO_SCHEDULE"
    assert _resume(auth_client, task_id).json()["error"]["code"] == "NO_SCHEDULE"
    _put(auth_client, task_id, interval_minutes=60)
    assert _pause(other_client, task_id).status_code == 404
    assert _resume(other_client, task_id).status_code == 404


def test_a_paused_schedule_needs_an_interval(approved, auth_client, factory) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    with factory() as db:
        try:
            db.execute(
                text("UPDATE research_tasks SET schedule_paused_at = now() WHERE id = :id"),
                {"id": task_id},
            )
            db.commit()
        except Exception as exc:  # noqa: BLE001
            assert "ck_research_tasks_schedule_paused" in str(exc)
        else:
            raise AssertionError("the check constraint should refuse a pause without a schedule")
