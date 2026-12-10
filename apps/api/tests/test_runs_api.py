"""Execution API on real PostgreSQL: starting runs, reading status, sources, claims and the
report, and the live SSE stream. Redis is replaced by a fake job sender; search, fetch and
AI by the fakes the worker tests use."""

import asyncio
import json
import threading
import time
import uuid
from typing import Any

import pytest
from sqlalchemy import select
from starlette.requests import ClientDisconnect

from app.api.v1.routes import runs as run_routes
from app.core.config import get_settings
from app.jobs import runs
from app.models import ResearchTask, TaskRun, TaskStatus
from tests.ai_helpers import API
from tests.run_fakes import FakeSearcher
from tests.test_run_reports import GOOD_REPORT, GOOD_S1, draft, reply
from tests.test_task_runs import _ctx


class Sender:
    def __init__(self, job_id: str | None = "sent") -> None:
        self.job_id = job_id
        self.calls: list[uuid.UUID] = []

    async def __call__(self, settings, run) -> str | None:  # type: ignore[no-untyped-def]
        self.calls.append(run.id)
        return None if self.job_id is None else f"run:{run.id}:{run.attempt}"


@pytest.fixture
def sender(app) -> Sender:  # type: ignore[no-untyped-def]
    s = Sender()
    app.dependency_overrides[run_routes.get_job_sender] = lambda: s
    yield s
    app.dependency_overrides.pop(run_routes.get_job_sender, None)


@pytest.fixture
def configure(app):  # type: ignore[no-untyped-def]
    """Override settings for the API (``configure(run_events_poll_seconds=0.05)``)."""

    def _set(**values: Any):  # type: ignore[no-untyped-def]
        settings = get_settings().model_copy(update=values)
        app.dependency_overrides[get_settings] = lambda: settings
        return settings

    yield _set
    app.dependency_overrides.pop(get_settings, None)


def _start(client, approved) -> Any:  # type: ignore[no-untyped-def]
    return client.post(f"{API}/tasks/{approved['task']['id']}/runs")


def _execute(factory, settings, run_id: str, **extra: Any) -> str:  # type: ignore[no-untyped-def]
    ctx = _ctx(factory, settings, searcher=FakeSearcher(per_query=1), **extra)
    return asyncio.run(runs.execute_run(ctx, run_id))


def _events(body: str) -> list[tuple[str, dict]]:
    out = []
    for block in body.split("\n\n"):
        lines = block.splitlines()
        name = next((line[7:] for line in lines if line.startswith("event: ")), None)
        data = next((line[6:] for line in lines if line.startswith("data: ")), None)
        if name and data is not None:
            out.append((name, json.loads(data)))
    return out


# --- starting a run ------------------------------------------------------------------------------


def test_start_run_queues_it_and_sends_the_job(approved, auth_client, sender, factory) -> None:  # type: ignore[no-untyped-def]
    response = _start(auth_client, approved)
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "queued" and body["trigger"] == "manual"
    assert body["attempt"] == 0 and body["report_id"] is None
    assert "checkpoint" not in body and "lease_owner" not in body
    assert sender.calls == [uuid.UUID(body["id"])]
    with factory() as db:
        run = db.get(TaskRun, uuid.UUID(body["id"]))
        assert run.enqueued_at is not None and run.arq_job_id == f"run:{run.id}:0"
        assert db.get(ResearchTask, run.task_id).status is TaskStatus.QUEUED


def test_start_run_without_redis_still_queues_it(approved, auth_client, app, factory) -> None:  # type: ignore[no-untyped-def]
    app.dependency_overrides[run_routes.get_job_sender] = lambda: Sender(job_id=None)
    response = _start(auth_client, approved)
    assert response.status_code == 202
    with factory() as db:
        run = db.get(TaskRun, uuid.UUID(response.json()["id"]))
        assert run.status == "queued" and run.enqueued_at is None  # the sweeper sends it


def test_second_start_conflicts(approved, auth_client, sender) -> None:  # type: ignore[no-untyped-def]
    assert _start(auth_client, approved).status_code == 202
    response = _start(auth_client, approved)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "RUN_ALREADY_ACTIVE"
    assert len(sender.calls) == 1


def test_task_without_approved_plan_is_not_eligible(auth_client, sender) -> None:  # type: ignore[no-untyped-def]
    task = auth_client.post(
        f"{API}/tasks", json={"title": "Draft", "objective": "A draft objective for testing."}
    ).json()
    response = auth_client.post(f"{API}/tasks/{task['id']}/runs")
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "TASK_NOT_ELIGIBLE" and error["details"]["reasons"]
    assert sender.calls == []


def test_start_requires_csrf(approved, auth_client, sender) -> None:  # type: ignore[no-untyped-def]
    response = auth_client.post(
        f"{API}/tasks/{approved['task']['id']}/runs", headers={"X-PARE-CSRF": "0"}
    )
    assert response.status_code == 403
    assert sender.calls == []


def test_start_is_rate_limited(approved, auth_client, sender, configure) -> None:  # type: ignore[no-untyped-def]
    configure(run_start_rate_limit_per_minute=1)
    assert _start(auth_client, approved).status_code == 202
    response = _start(auth_client, approved)
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "RATE_LIMITED"


def test_other_users_cannot_see_or_start_runs(approved, auth_client, other_client, sender) -> None:  # type: ignore[no-untyped-def]
    run_id = _start(auth_client, approved).json()["id"]
    task_id = approved["task"]["id"]
    assert other_client.post(f"{API}/tasks/{task_id}/runs").status_code == 404
    for path in (
        f"/tasks/{task_id}/runs",
        f"/runs/{run_id}",
        f"/runs/{run_id}/sources",
        f"/runs/{run_id}/claims",
        f"/runs/{run_id}/report",
        f"/runs/{run_id}/events",
    ):
        response = other_client.get(f"{API}{path}")
        assert response.status_code == 404, path
    assert other_client.get(f"{API}/runs/{uuid.uuid4()}").status_code == 404


# --- reading a finished run ----------------------------------------------------------------------


def test_finished_run_status_sources_claims_and_report(
    approved, auth_client, sender, adapter, ai, models, factory, settings
) -> None:  # type: ignore[no-untyped-def]
    run_id = _start(auth_client, approved).json()["id"]
    not_ready = auth_client.get(f"{API}/runs/{run_id}/report")
    assert not_ready.status_code == 404
    assert not_ready.json()["error"]["code"] == "REPORT_NOT_READY"

    adapter.script("extract-model", [GOOD_S1, reply()])
    adapter.script("report-model", [GOOD_REPORT])
    assert _execute(factory, settings, run_id, ai=ai) == "completed"

    run = auth_client.get(f"{API}/runs/{run_id}").json()
    assert run["status"] == "completed" and run["finished_at"] is not None
    assert run["completed_steps"] == ["search", "fetch", "extract", "format", "verify", "finish"]
    assert run["sources"]["captured"] == 2
    assert run["claims"] == {"supported": 1, "unsupported": 1, "extraction_failed": 0}
    assert run["report_id"] is not None

    sources = auth_client.get(f"{API}/runs/{run_id}/sources").json()
    assert sources["total"] == 2
    assert [s["citation_id"] for s in sources["items"]] == ["S1", "S2"]
    assert all("extracted_text" not in s for s in sources["items"])

    supported = auth_client.get(f"{API}/runs/{run_id}/claims?status=supported").json()
    assert supported["total"] == 1
    claim = supported["items"][0]
    assert claim["citation_id"] == "S1" and claim["value"] == "10 million dollars"
    assert auth_client.get(f"{API}/runs/{run_id}/claims").json()["total"] == 2
    assert auth_client.get(f"{API}/runs/{run_id}/claims?status=bogus").status_code == 422

    report = auth_client.get(f"{API}/runs/{run_id}/report").json()
    assert report["id"] == run["report_id"]
    assert "10 million dollars [S1]" in report["content_markdown"]
    assert [s["id"] for s in report["sources"]] == ["S1"]
    assert report["sources"][0]["url"] == sources["items"][0]["url"]

    listed = auth_client.get(f"{API}/tasks/{approved['task']['id']}/runs").json()
    assert listed["total"] == 1 and listed["items"][0]["report_id"] == report["id"]


def test_rejected_report_run_has_no_report(
    approved, auth_client, sender, adapter, ai, models, factory, settings
) -> None:  # type: ignore[no-untyped-def]
    run_id = _start(auth_client, approved).json()["id"]
    adapter.script("extract-model", [GOOD_S1, reply()])
    adapter.script("report-model", [draft("Funding [S9]")] * settings.report_max_format_attempts)
    assert _execute(factory, settings, run_id, ai=ai) == "failed"
    run = auth_client.get(f"{API}/runs/{run_id}").json()
    assert run["status"] == "failed" and run["error_code"] == "REPORT_REJECTED"
    assert run["report_id"] is None
    response = auth_client.get(f"{API}/runs/{run_id}/report")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "REPORT_NOT_READY"


# --- live status (SSE) ---------------------------------------------------------------------------


def test_events_for_a_finished_run_send_one_snapshot_and_close(
    approved, auth_client, sender, factory, settings, configure
) -> None:  # type: ignore[no-untyped-def]
    configure(run_events_poll_seconds=0.05)
    run_id = _start(auth_client, approved).json()["id"]
    assert _execute(factory, settings, run_id) == "completed"
    response = auth_client.get(f"{API}/runs/{run_id}/events")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    events = _events(response.text)
    assert [name for name, _ in events] == ["run"]
    assert events[0][1]["status"] == "completed" and events[0][1]["id"] == run_id
    assert "id: " in response.text
    assert run_routes._streams == {}  # the slot was released


def test_events_follow_a_run_until_it_finishes(
    approved, auth_client, sender, factory, settings, configure
) -> None:  # type: ignore[no-untyped-def]
    configure(run_events_poll_seconds=0.02, run_events_max_seconds=60)
    run_id = _start(auth_client, approved).json()["id"]

    def work() -> None:
        time.sleep(0.3)  # the stream sends the queued snapshot first
        _execute(factory, settings, run_id)

    worker = threading.Thread(target=work)
    worker.start()
    try:
        response = auth_client.get(f"{API}/runs/{run_id}/events")
    finally:
        worker.join()
    events = [data for name, data in _events(response.text) if name == "run"]
    statuses = [e["status"] for e in events]
    assert statuses[0] == "queued" and statuses[-1] == "completed"
    assert "running" in statuses
    assert len(events) >= 3  # step changes are streamed, not only the end state
    assert run_routes._streams == {}


def test_events_stream_limit_per_user(approved, auth_client, sender, factory, configure) -> None:  # type: ignore[no-untyped-def]
    configure(
        run_events_max_streams_per_user=1, run_events_poll_seconds=0.02, run_events_max_seconds=0.2
    )
    run_id = _start(auth_client, approved).json()["id"]
    with factory() as db:
        owner_id = db.scalar(select(TaskRun.owner_id).where(TaskRun.id == uuid.UUID(run_id)))
    held = run_routes.StreamSlot.acquire(owner_id, 1)
    assert held is not None
    response = auth_client.get(f"{API}/runs/{run_id}/events")
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "TOO_MANY_STREAMS"
    held.release()
    # The run stays queued, so this stream ends on its time limit and frees the slot.
    response = auth_client.get(f"{API}/runs/{run_id}/events")
    assert response.status_code == 200
    assert [name for name, _ in _events(response.text)] == ["run", "timeout"]
    assert run_routes.active_streams(owner_id) == 0


# The per-user counter must come back down however a stream ends.

SNAP = {
    "id": "r",
    "status": "running",
    "current_step": "fetch",
    "attempt": 1,
    "checkpoint_at": None,
    "created_at": "2026-12-10T00:00:00+00:00",
}


def _stream(settings, slot, *, disconnect_after: int | None = None, snapshot=None):  # type: ignore[no-untyped-def]
    calls = {"n": 0}

    async def is_disconnected() -> bool:
        calls["n"] += 1
        return disconnect_after is not None and calls["n"] > disconnect_after

    return run_routes.run_event_stream(
        uuid.uuid4(), settings, slot, is_disconnected, snapshot or (lambda run_id: dict(SNAP))
    )


def _slot() -> tuple[uuid.UUID, run_routes.StreamSlot]:
    user_id = uuid.uuid4()
    slot = run_routes.StreamSlot.acquire(user_id, 5)
    assert slot is not None and run_routes.active_streams(user_id) == 1
    return user_id, slot


def _fast(**values: Any):  # type: ignore[no-untyped-def]
    return get_settings().model_copy(
        update={"run_events_poll_seconds": 0.01, "run_events_max_seconds": 0.1, **values}
    )


async def _drain(stream) -> list[str]:  # type: ignore[no-untyped-def]
    return [chunk async for chunk in stream]


def test_stream_slot_released_on_timeout() -> None:
    user_id, slot = _slot()
    chunks = asyncio.run(_drain(_stream(_fast(), slot)))
    assert chunks[-1].startswith("event: timeout")
    assert run_routes.active_streams(user_id) == 0


def test_stream_slot_released_on_client_disconnect() -> None:
    user_id, slot = _slot()
    chunks = asyncio.run(
        _drain(_stream(_fast(run_events_max_seconds=60), slot, disconnect_after=1))
    )
    assert sum(c.startswith("event: run") for c in chunks) == 1
    assert run_routes.active_streams(user_id) == 0


def test_stream_slot_released_when_closed_early_or_cancelled() -> None:
    user_id, slot = _slot()

    async def close_early() -> None:
        stream = _stream(_fast(run_events_max_seconds=60), slot)
        await anext(stream)  # retry
        await anext(stream)  # first snapshot
        await stream.aclose()

    asyncio.run(close_early())
    assert run_routes.active_streams(user_id) == 0

    user_id, slot = _slot()

    async def cancelled() -> None:
        async def consume() -> None:
            await _drain(_stream(_fast(run_events_max_seconds=60), slot))

        task = asyncio.create_task(consume())
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancelled())
    assert run_routes.active_streams(user_id) == 0


def test_stream_slot_released_on_error() -> None:
    user_id, slot = _slot()

    def broken(run_id: uuid.UUID) -> dict:
        raise RuntimeError("database went away")

    with pytest.raises(RuntimeError):
        asyncio.run(_drain(_stream(_fast(), slot, snapshot=broken)))
    assert run_routes.active_streams(user_id) == 0


def test_stream_slot_released_when_the_body_never_starts() -> None:
    """A client that goes away before the first byte: the generator never runs, so its
    ``finally`` can't release the slot; the response must."""
    user_id, slot = _slot()
    response = run_routes.SlotStreamingResponse(
        _stream(_fast(), slot), slot, media_type="text/event-stream"
    )

    async def receive() -> dict:
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        raise OSError("client went away")

    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}}
    with pytest.raises((OSError, ClientDisconnect)):  # Starlette may wrap the OSError
        asyncio.run(response(scope, receive, send))
    assert run_routes.active_streams(user_id) == 0
    slot.release()  # releasing twice is harmless
    assert run_routes.active_streams(user_id) == 0


# --- over real HTTP: events must arrive while the stream is still open ---------------------------


@pytest.fixture
def live_server(app):  # type: ignore[no-untyped-def]
    """The app served by uvicorn on 127.0.0.1 (TestClient buffers whole responses, so it can't
    show that the middleware stack streams events instead of holding them back)."""
    import socket

    import uvicorn

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=10)


def test_events_stream_over_real_http(
    approved, auth_client, sender, configure, live_server
) -> None:  # type: ignore[no-untyped-def]
    import httpx

    configure(run_events_poll_seconds=0.05, run_events_max_seconds=3)
    run_id = _start(auth_client, approved).json()["id"]  # stays queued: no worker
    cookie = "; ".join(f"{k}={v}" for k, v in auth_client.cookies.items())
    started = time.monotonic()
    first_event_at = None
    body = ""
    with (
        httpx.Client(base_url=live_server, headers={"Cookie": cookie}, timeout=10) as http,
        http.stream("GET", f"{API}/runs/{run_id}/events") as response,
    ):
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        for chunk in response.iter_text():
            body += chunk
            if first_event_at is None and "event: run" in body:
                first_event_at = time.monotonic() - started
    total = time.monotonic() - started
    assert total >= 2.5  # the stream stayed open until its time limit
    # Sent at once, not buffered until the stream closed (relative, so a loaded machine's
    # slow start doesn't fail it).
    assert first_event_at is not None and first_event_at < total - 1.0
    assert [name for name, _ in _events(body)] == ["run", "timeout"]
    assert run_routes._streams == {}
