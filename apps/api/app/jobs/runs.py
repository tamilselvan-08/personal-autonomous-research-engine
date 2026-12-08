"""ARQ job functions for task runs.

``execute_run`` is a skeleton: it walks a list of named steps, checkpointing after each,
and completes the run. Later phases replace the placeholder steps with search, reading and
extraction. Everything durable goes through ``run_service`` (PostgreSQL); a job message is
only a hint, so duplicates and late deliveries are harmless.

Database calls are synchronous (SQLAlchemy sync sessions), so they run in a thread to keep
the worker's event loop free.
"""

import asyncio
import logging
import os
import socket
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from app.core.config import Settings, get_settings
from app.core.db import get_session_factory
from app.services import run_service
from app.services.run_service import LeaseLostError

logger = logging.getLogger("pare.worker")

# Placeholder pipeline. Each step must be safe to re-run after a crash: the checkpoint says
# which steps finished, and a recovered run resumes after the last finished step.
STEPS: tuple[str, ...] = ("prepare", "finish")

StepHook = Callable[[str, dict[str, Any]], Awaitable[None]]


async def _noop_step(step: str, checkpoint: dict[str, Any]) -> None:
    return None


def new_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


async def startup(ctx: dict[str, Any]) -> None:
    ctx["settings"] = get_settings()
    ctx["session_factory"] = get_session_factory()
    ctx["worker_id"] = new_worker_id()
    logger.info("worker started", extra={"worker_id": ctx["worker_id"]})


async def shutdown(ctx: dict[str, Any]) -> None:
    logger.info("worker stopping", extra={"worker_id": ctx.get("worker_id")})


def _call(ctx: dict[str, Any], fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run one run_service call in its own session (called in a worker thread)."""
    with ctx["session_factory"]() as db:
        return fn(db, *args, **kwargs)


async def _db(ctx: dict[str, Any], fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    return await asyncio.to_thread(_call, ctx, fn, *args, **kwargs)


async def _keep_lease(
    ctx: dict[str, Any], run_id: uuid.UUID, lost: asyncio.Event, interval: float
) -> None:
    settings: Settings = ctx["settings"]
    while True:
        await asyncio.sleep(interval)
        try:
            await _db(ctx, run_service.heartbeat, settings, run_id, ctx["worker_id"])
        except LeaseLostError:
            lost.set()
            return


async def execute_run(ctx: dict[str, Any], run_id: str) -> str:
    """Work on one run. Returns a short outcome string (stored by ARQ as the job result)."""
    settings: Settings = ctx["settings"]
    worker_id: str = ctx["worker_id"]
    rid = uuid.UUID(run_id)
    run = await _db(ctx, run_service.claim_run, settings, rid, worker_id)
    if run is None:
        return "skipped"  # not queued, not due, or another worker has it

    step_hook: StepHook = ctx.get("step_hook", _noop_step)
    checkpoint: dict[str, Any] = dict(run.checkpoint or {})
    done: list[str] = list(checkpoint.get("completed_steps", []))
    lost = asyncio.Event()
    keeper = asyncio.create_task(
        _keep_lease(ctx, rid, lost, interval=max(1.0, settings.run_lease_seconds / 3))
    )
    step = "start"
    try:
        for step in STEPS:
            if lost.is_set():
                raise LeaseLostError(f"lease on run {rid} was lost")
            if step in done:
                continue  # finished in an earlier attempt
            await step_hook(step, checkpoint)
            done.append(step)
            checkpoint = {**checkpoint, "completed_steps": list(done)}
            await _db(ctx, run_service.save_checkpoint, settings, rid, worker_id, step, checkpoint)
        await _db(ctx, run_service.complete_run, rid, worker_id)
        logger.info("run completed", extra={"run_id": run_id, "attempt": run.attempt})
        return "completed"
    except LeaseLostError:
        logger.warning("run lease lost; stopping", extra={"run_id": run_id})
        return "lease_lost"
    except Exception as exc:
        # Full details go to the log; the run stores only the step and the error type.
        logger.exception("run step failed", extra={"run_id": run_id, "step": step})
        try:
            requeued = await _db(
                ctx,
                run_service.fail_run,
                settings,
                rid,
                worker_id,
                code="RUN_STEP_FAILED",
                message=f"Step '{step}' failed ({type(exc).__name__}).",
                retryable=True,
            )
        except LeaseLostError:
            return "lease_lost"
        return "retrying" if requeued else "failed"
    finally:
        keeper.cancel()


async def sweep(ctx: dict[str, Any]) -> dict[str, int]:
    """Recover runs of lost workers, then (re)send job messages Redis doesn't have."""
    settings: Settings = ctx["settings"]
    recovered = await _db(ctx, run_service.recover_runs, settings)
    requests = await _db(ctx, run_service.runs_needing_enqueue, settings)
    sent = 0
    for req in requests:
        await ctx["redis"].enqueue_job(
            "execute_run", str(req.run_id), _job_id=req.job_id, _defer_until=req.defer_until
        )
        if await _db(ctx, run_service.mark_enqueued, req.run_id, req.job_id):
            sent += 1
    if recovered.requeued or recovered.failed or sent:
        logger.info(
            "sweep",
            extra={"requeued": recovered.requeued, "failed": recovered.failed, "enqueued": sent},
        )
    return {"requeued": recovered.requeued, "failed": recovered.failed, "enqueued": sent}
