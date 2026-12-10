"""Execution API: start and cancel runs, read their status, sources, claims and report,
stream live status (SSE), and set a task's recurring schedule.

Long work never runs here: starting a run only inserts a ``queued`` row and sends a job
message; the ARQ worker does the rest. If Redis is down the run still starts, and the
worker's sweeper sends the message later.
"""

import asyncio
import json
import threading
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response, StreamingResponse
from starlette.types import Receive, Scope, Send

from app.api.deps import AppSettings, CurrentUser, DbSession, Pagination
from app.api.v1.routes.plans import AIServiceDep
from app.core.config import Settings
from app.core.db import get_session_factory
from app.core.errors import RateLimitedError
from app.core.rate_limit import SlidingWindowRateLimiter
from app.jobs import queue
from app.models import TaskRun
from app.schemas.common import ErrorResponse, Page
from app.schemas.run import (
    AskIn,
    AskOut,
    ClaimOut,
    ReportMessageOut,
    ReportOut,
    RunChangesOut,
    RunOut,
    RunSummaryOut,
    SourceOut,
)
from app.schemas.task import ScheduleIn, TaskOut
from app.services import (
    change_service,
    followup_service,
    report_export_service,
    run_query_service,
    run_service,
    schedule_service,
    task_service,
)
from app.services.report_export_service import ExportFormat

router = APIRouter(
    tags=["runs"],
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)

JobSender = Callable[[Settings, TaskRun], Awaitable[str | None]]


def get_job_sender() -> JobSender:
    """Dependency so tests can replace Redis."""
    return queue.send_run_job


JobSenderDep = Annotated[JobSender, Depends(get_job_sender)]

_start_limiter: SlidingWindowRateLimiter | None = None


def _check_start_rate(settings: Settings, user_id: uuid.UUID) -> None:
    global _start_limiter
    limit = settings.run_start_rate_limit_per_minute
    if _start_limiter is None or _start_limiter.limit != limit:
        _start_limiter = SlidingWindowRateLimiter(limit, 60)
    if not _start_limiter.hit(str(user_id)):
        raise RateLimitedError(f"Too many runs started. You can start {limit} per minute.")


# --- starting and listing runs ------------------------------------------------------------------


@router.post(
    "/tasks/{task_id}/runs",
    response_model=RunOut,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        409: {"model": ErrorResponse, "description": "A run is already active, or not eligible"},
        429: {"model": ErrorResponse},
    },
    summary="Start a run of the task's approved plan",
)
async def start_run(
    task_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    settings: AppSettings,
    send_job: JobSenderDep,
) -> RunOut:
    _check_start_rate(settings, user.id)

    def _create() -> TaskRun:
        run = run_service.create_run(db, settings, user.id, task_id, actor_id=user.id)
        db.refresh(run)
        return run

    run = await run_in_threadpool(_create)
    job_id = await send_job(settings, run)  # None when Redis is unavailable: the sweeper sends it
    await run_in_threadpool(queue.record_sent, db, run.id, job_id)
    return await run_in_threadpool(run_query_service.get_run, db, user.id, run.id)


@router.get("/tasks/{task_id}/runs", response_model=Page[RunSummaryOut], summary="Runs of a task")
def list_runs(
    task_id: uuid.UUID, user: CurrentUser, db: DbSession, params: Pagination
) -> Page[RunSummaryOut]:
    return run_query_service.list_runs(db, user.id, task_id, params)


@router.get("/runs/{run_id}", response_model=RunOut, summary="Run status")
def get_run(run_id: uuid.UUID, user: CurrentUser, db: DbSession) -> RunOut:
    return run_query_service.get_run(db, user.id, run_id)


@router.post(
    "/runs/{run_id}/cancel",
    response_model=RunOut,
    summary="Cancel a queued or running run",
    responses={409: {"model": ErrorResponse}},
)
def cancel_run(run_id: uuid.UUID, user: CurrentUser, db: DbSession) -> RunOut:
    """Stops the run. Pages already read are kept; no report is written. Cancelling twice
    is harmless; a finished run can't be cancelled (409 RUN_NOT_CANCELLABLE). The task's
    schedule, if any, keeps running."""
    run = run_service.cancel_run(db, user.id, run_id)
    return run_query_service.run_out(db, run)


@router.get(
    "/runs/{run_id}/sources",
    response_model=Page[SourceOut],
    summary="Sources a run found (without page text)",
)
def list_sources(
    run_id: uuid.UUID, user: CurrentUser, db: DbSession, params: Pagination
) -> Page[SourceOut]:
    return run_query_service.list_sources(db, user.id, run_id, params)


@router.get("/runs/{run_id}/claims", response_model=Page[ClaimOut], summary="Extracted claims")
def list_claims(
    run_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    params: Pagination,
    claim_status: Annotated[
        Literal["supported", "unsupported"] | None, Query(alias="status")
    ] = None,
) -> Page[ClaimOut]:
    return run_query_service.list_claims(db, user.id, run_id, params, claim_status)


@router.get(
    "/runs/{run_id}/report",
    response_model=ReportOut,
    summary="The run's verified report (only reports that passed the Citation Guard exist)",
)
def get_report(run_id: uuid.UUID, user: CurrentUser, db: DbSession) -> ReportOut:
    return run_query_service.get_report(db, user.id, run_id)


@router.get(
    "/runs/{run_id}/report/export",
    summary="Download the run's report as PDF, Word, CSV, Markdown or JSON",
    response_class=Response,
    responses={
        200: {
            "content": {media: {} for media in report_export_service.MEDIA_TYPES.values()},
            "description": "The report file, as an attachment.",
        },
        422: {"model": ErrorResponse},
    },
)
def export_report(
    run_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    settings: AppSettings,
    format: Annotated[ExportFormat, Query(description="pdf, docx, csv, md or json")],
) -> Response:
    """The Markdown export is the stored report as is; PDF and Word are rendered from it
    (text escaped, only http(s) links); CSV and JSON add the verified claims. CSV cells that
    would run as spreadsheet formulas are neutralised."""
    file = report_export_service.export_report(db, settings, user.id, run_id, format)
    return Response(
        content=file.content,
        media_type=file.media_type,
        headers={
            "Content-Disposition": file.content_disposition(),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


# --- follow-up questions (migration 0012) -------------------------------------------------------

_ask_limiter: SlidingWindowRateLimiter | None = None


def _check_ask_rate(settings: Settings, user_id: uuid.UUID) -> None:
    global _ask_limiter
    limit = settings.followup_rate_limit_per_minute
    if _ask_limiter is None or _ask_limiter.limit != limit:
        _ask_limiter = SlidingWindowRateLimiter(limit, 60)
    if not _ask_limiter.hit(str(user_id)):
        raise RateLimitedError(f"Too many questions. You can ask {limit} per minute.")


@router.get(
    "/runs/{run_id}/messages",
    response_model=list[ReportMessageOut],
    summary="The report's follow-up conversation, oldest first",
)
def list_messages(run_id: uuid.UUID, user: CurrentUser, db: DbSession) -> list[ReportMessageOut]:
    return followup_service.list_messages(db, user.id, run_id)


@router.post(
    "/runs/{run_id}/ask",
    response_model=AskOut,
    summary="Ask a follow-up question about a completed report",
    responses={
        409: {"model": ErrorResponse, "description": "No report yet, thread full, or no model"},
        422: {"model": ErrorResponse, "description": "Invalid question, or answer rejected"},
        429: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
        504: {"model": ErrorResponse},
    },
)
def ask(
    run_id: uuid.UUID,
    body: AskIn,
    user: CurrentUser,
    db: DbSession,
    settings: AppSettings,
    ai: AIServiceDep,
) -> AskOut:
    """Answered only from this run's report, verified values and captured pages, through the
    user's Summarizer model. The answer must pass the Citation Guard; otherwise nothing is
    saved (``ANSWER_REJECTED``)."""
    _check_ask_rate(settings, user.id)
    question, answer = followup_service.ask(db, ai, settings, user.id, run_id, body.question)
    return AskOut(question=question, answer=answer)


# --- live status (SSE) ----------------------------------------------------------------------------

_streams: dict[uuid.UUID, int] = defaultdict(int)
_streams_lock = threading.Lock()


class StreamSlot:
    """One of a user's concurrent event streams. ``release`` is safe to call more than once,
    so every exit path (end, timeout, disconnect, cancellation, error) can call it."""

    def __init__(self, user_id: uuid.UUID) -> None:
        self.user_id = user_id
        self._released = False

    @classmethod
    def acquire(cls, user_id: uuid.UUID, limit: int) -> "StreamSlot | None":
        with _streams_lock:
            if _streams[user_id] >= limit:
                return None
            _streams[user_id] += 1
        return cls(user_id)

    def release(self) -> None:
        with _streams_lock:
            if self._released:
                return
            self._released = True
            _streams[self.user_id] -= 1
            if _streams[self.user_id] <= 0:
                del _streams[self.user_id]


def active_streams(user_id: uuid.UUID) -> int:
    with _streams_lock:
        return _streams.get(user_id, 0)


class SlotStreamingResponse(StreamingResponse):
    """Releases the stream slot however the response ends, including a client that
    disconnects before the body generator ever starts (an unstarted generator's
    ``finally`` would never run)."""

    def __init__(self, content: AsyncIterator[str], slot: StreamSlot, **kwargs: object) -> None:
        super().__init__(content, **kwargs)  # type: ignore[arg-type]
        self.slot = slot

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.slot.release()


def _snapshot(run_id: uuid.UUID) -> dict | None:
    with get_session_factory()() as db:
        run = db.get(TaskRun, run_id)
        if run is None:
            return None
        return run_query_service.run_out(db, run).model_dump(mode="json")


def _event(name: str, data: dict, event_id: str | None = None) -> str:
    lines = [f"event: {name}"]
    if event_id:
        lines.append(f"id: {event_id}")
    lines.append(f"data: {json.dumps(data, separators=(',', ':'))}")
    return "\n".join(lines) + "\n\n"


async def run_event_stream(
    run_id: uuid.UUID,
    settings: Settings,
    slot: StreamSlot,
    is_disconnected: Callable[[], Awaitable[bool]],
    snapshot: Callable[[uuid.UUID], dict | None] = _snapshot,
) -> AsyncIterator[str]:
    """Poll the run row and send a snapshot whenever it changes; end on a terminal state,
    a client disconnect or ``run_events_max_seconds``. The slot is released in ``finally``."""
    loop = asyncio.get_running_loop()
    try:
        deadline = loop.time() + settings.run_events_max_seconds
        last_key: tuple | None = None
        last_sent = loop.time()
        yield "retry: 3000\n\n"
        while True:
            if await is_disconnected():
                return
            snap = await asyncio.to_thread(snapshot, run_id)
            if snap is None:  # the task (and its runs) was deleted
                yield _event("gone", {"id": str(run_id)})
                return
            key = (snap["status"], snap["current_step"], snap["attempt"], snap["checkpoint_at"])
            if key != last_key:
                last_key = key
                last_sent = loop.time()
                yield _event("run", snap, snap["checkpoint_at"] or snap["created_at"])
            if snap["status"] in run_query_service.TERMINAL_RUN_STATUSES:
                return
            now = loop.time()
            if now >= deadline:
                yield _event("timeout", {"reconnect": True})
                return
            if now - last_sent >= settings.run_events_heartbeat_seconds:
                last_sent = now
                yield ": ping\n\n"
            await asyncio.sleep(settings.run_events_poll_seconds)
    finally:
        slot.release()


@router.get(
    "/runs/{run_id}/events",
    responses={
        200: {"content": {"text/event-stream": {}}, "description": "Server-sent events"},
        429: {"model": ErrorResponse, "description": "Too many open streams"},
    },
    summary="Live run status (server-sent events)",
)
async def run_events(
    run_id: uuid.UUID,
    request: Request,
    user: CurrentUser,
    db: DbSession,
    settings: AppSettings,
) -> StreamingResponse:
    await run_in_threadpool(run_query_service.get_owned_run, db, user.id, run_id)
    # Give the request's connection back now: the stream polls with short sessions of its own.
    await run_in_threadpool(db.close)
    slot = StreamSlot.acquire(user.id, settings.run_events_max_streams_per_user)
    if slot is None:
        raise RateLimitedError(
            "Too many live status streams are open. Close one and try again.",
            code="TOO_MANY_STREAMS",
        )
    try:
        stream = run_event_stream(run_id, settings, slot, request.is_disconnected)
        return SlotStreamingResponse(
            stream,
            slot,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
    except BaseException:
        slot.release()
        raise


@router.get(
    "/runs/{run_id}/changes",
    response_model=RunChangesOut,
    responses={404: {"model": ErrorResponse}},
    summary="What changed since the previous completed run of the same task",
)
def get_changes(run_id: uuid.UUID, user: CurrentUser, db: DbSession) -> dict:
    return change_service.get_changes(db, user.id, run_id)


# --- schedules ----------------------------------------------------------------------------------


@router.put(
    "/tasks/{task_id}/schedule",
    response_model=TaskOut,
    responses={409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
    summary="Run the task on a recurring schedule",
)
def set_schedule(
    task_id: uuid.UUID, data: ScheduleIn, user: CurrentUser, db: DbSession, settings: AppSettings
) -> TaskOut:
    task = schedule_service.set_schedule(db, settings, user.id, task_id, data)
    return task_service.to_out(task)


@router.post(
    "/tasks/{task_id}/schedule/pause",
    response_model=TaskOut,
    responses={409: {"model": ErrorResponse}},
    summary="Pause the schedule (keeps its interval and run limit)",
)
def pause_schedule(task_id: uuid.UUID, user: CurrentUser, db: DbSession) -> TaskOut:
    return task_service.to_out(schedule_service.pause_schedule(db, user.id, task_id))


@router.post(
    "/tasks/{task_id}/schedule/resume",
    response_model=TaskOut,
    responses={409: {"model": ErrorResponse}},
    summary="Resume a paused schedule; the next run is one interval from now",
)
def resume_schedule(task_id: uuid.UUID, user: CurrentUser, db: DbSession) -> TaskOut:
    return task_service.to_out(schedule_service.resume_schedule(db, user.id, task_id))


@router.delete("/tasks/{task_id}/schedule", response_model=TaskOut, summary="Stop the schedule")
def clear_schedule(task_id: uuid.UUID, user: CurrentUser, db: DbSession) -> TaskOut:
    task = schedule_service.clear_schedule(db, user.id, task_id)
    return task_service.to_out(task)
