"""ARQ job functions for task runs.

``execute_run`` walks the steps ``search -> fetch -> finish`` for one run:

- **search**: the approved plan's search queries go to SearXNG; result URLs are
  normalised, de-duplicated and capped by the run's source budget.
- **fetch**: each candidate is read safely (SSRF guard, robots.txt, per-domain rate limit,
  headless Chromium, block detection, trafilatura) and recorded in ``captured_sources``;
  captured pages get citation ids [S1], [S2], ... A single bad page never fails the run.
- **finish**: summary counts.

Progress is checkpointed after every query and every URL, so a run recovered after a crash
continues where it stopped, without searching or fetching anything twice. Everything
durable goes through PostgreSQL (``run_service`` / ``source_service``); a job message is only
a hint, so duplicates and late deliveries are harmless.

Database calls are synchronous (SQLAlchemy sync sessions), so they run in a thread to keep
the worker's event loop free.
"""

import asyncio
import logging
import os
import re
import socket
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import Settings, get_settings
from app.core.db import get_session_factory
from app.fetch import rate_limit
from app.fetch.browser import PlaywrightBrowser
from app.fetch.fetcher import FetchOutcome, PageFetcher
from app.fetch.robots import RobotsCache
from app.models.enums import SourceStatus
from app.search.searxng import SearxngClient
from app.services import run_service, source_service
from app.services.run_service import LeaseLostError
from app.services.source_service import RunPlan, RunPlanError, SourceHit

logger = logging.getLogger("pare.worker")

STEPS: tuple[str, ...] = ("search", "fetch", "finish")

# Per-entity query templates ("{company_name} funding round") need entities found first;
# the discovery search uses only the plain queries.
_PLACEHOLDER = re.compile(r"\{[^{}]+\}")

Checkpoint = dict[str, Any]
Save = Callable[[str, Checkpoint], Awaitable[None]]


def new_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


def _call(ctx: dict[str, Any], fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run one service call in its own session (called in a worker thread)."""
    with ctx["session_factory"]() as db:
        return fn(db, *args, **kwargs)


async def _db(ctx: dict[str, Any], fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    return await asyncio.to_thread(_call, ctx, fn, *args, **kwargs)


# --- worker lifecycle ---------------------------------------------------------------------------


def build_pipeline(ctx: dict[str, Any]) -> None:
    """Create the searcher and fetcher unless already present (tests inject fakes)."""
    settings: Settings = ctx["settings"]
    if "searcher" not in ctx:
        ctx["searcher"] = SearxngClient(
            settings.searxng_url, timeout=settings.searxng_timeout_seconds
        )
    if "fetcher" not in ctx:

        async def limiter(domain: str, interval: float) -> None:
            wait = await _db(ctx, rate_limit.acquire, domain, interval)
            if wait > 0:
                await asyncio.sleep(wait)

        browser = PlaywrightBrowser()
        ctx["browser"] = browser
        ctx["fetcher"] = PageFetcher(
            browser=browser,
            robots=RobotsCache(
                user_agent=settings.fetch_user_agent,
                token=settings.robots_product_name,
                ttl_seconds=settings.robots_cache_seconds,
                allowed_ports=settings.fetch_allowed_ports,
            ),
            rate_limiter=limiter,
            user_agent=settings.fetch_user_agent,
            timeout=settings.fetch_timeout_seconds,
            max_bytes=settings.fetch_max_bytes,
            max_text_chars=settings.fetch_max_text_chars,
            domain_interval=settings.fetch_domain_interval_seconds,
            allowed_ports=settings.fetch_allowed_ports,
        )


async def close_pipeline(ctx: dict[str, Any]) -> None:
    browser = ctx.pop("browser", None)
    if browser is not None:
        await browser.close()


async def startup(ctx: dict[str, Any]) -> None:
    ctx["settings"] = get_settings()
    ctx["session_factory"] = get_session_factory()
    ctx["worker_id"] = new_worker_id()
    build_pipeline(ctx)
    logger.info("worker started", extra={"worker_id": ctx["worker_id"]})


async def shutdown(ctx: dict[str, Any]) -> None:
    await close_pipeline(ctx)
    logger.info("worker stopping", extra={"worker_id": ctx.get("worker_id")})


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


# --- steps --------------------------------------------------------------------------------------


def plan_queries(plan: RunPlan) -> list[str]:
    """Unique plain search queries of the approved plan, in plan order, within its query
    limit. Per-entity templates are left for a later phase."""
    seen: set[str] = set()
    queries: list[str] = []
    for subtask in plan.content.subtasks:
        for query in subtask.search_queries:
            text = " ".join(str(query).split())
            if text and not _PLACEHOLDER.search(text) and text.lower() not in seen:
                seen.add(text.lower())
                queries.append(text)
    return queries[: plan.content.limits.max_search_queries]


def source_budget(settings: Settings, plan: RunPlan) -> int:
    limits = plan.content.limits
    return max(
        1, min(settings.run_max_sources, limits.max_target_entities * limits.max_pages_per_entity)
    )


async def step_search(
    ctx: dict[str, Any], plan: RunPlan, checkpoint: Checkpoint, save: Save, lost: asyncio.Event
) -> Checkpoint:
    settings: Settings = ctx["settings"]
    state = dict(checkpoint.get("search") or {"done_queries": [], "candidates": []})
    done: list[str] = list(state["done_queries"])
    candidates: list[dict[str, Any]] = list(state["candidates"])
    seen = {c["url"] for c in candidates}
    budget = source_budget(settings, plan)
    for query in plan_queries(plan):
        if query in done:
            continue
        if len(candidates) >= budget:
            break
        if lost.is_set():
            raise LeaseLostError("lease lost during search")
        hits = await ctx["searcher"].search(query, limit=settings.search_results_per_query)
        for hit in hits:
            if hit.url in seen or len(candidates) >= budget:
                continue
            seen.add(hit.url)
            candidates.append(
                {"url": hit.url, "query": hit.query, "rank": hit.rank, "engine": hit.engine}
            )
        done.append(query)
        checkpoint = {**checkpoint, "search": {"done_queries": done, "candidates": candidates}}
        await save("search", checkpoint)
    return {**checkpoint, "search": {"done_queries": done, "candidates": candidates}}


async def step_fetch(
    ctx: dict[str, Any], plan: RunPlan, checkpoint: Checkpoint, save: Save, lost: asyncio.Event
) -> Checkpoint:
    worker_id: str = ctx["worker_id"]
    candidates = (checkpoint.get("search") or {}).get("candidates", [])
    attempted = await _db(ctx, source_service.attempted_urls, plan.run_id)
    deadline = plan.started_at + timedelta(minutes=plan.content.limits.max_execution_minutes)
    for candidate in candidates:
        url = candidate["url"]
        if url in attempted:
            continue  # recorded in an earlier attempt: never fetched twice
        if lost.is_set():
            raise LeaseLostError("lease lost during fetch")
        if datetime.now(UTC) >= deadline:
            checkpoint = {**checkpoint, "stop_reason": "TIME_LIMIT"}
            await save("fetch", checkpoint)
            break
        try:
            outcome = await ctx["fetcher"].fetch(url)
        except Exception as exc:  # one page's failure (browser crash, bug) never fails the run
            logger.warning(
                "fetch error", extra={"run_id": str(plan.run_id), "url": url}, exc_info=True
            )
            outcome = FetchOutcome(
                SourceStatus.FAILED, url, reason=f"FETCH_ERROR:{type(exc).__name__}"[:120]
            )
        hit = SourceHit(
            url=url,
            query=candidate.get("query"),
            rank=candidate.get("rank"),
            engine=candidate.get("engine"),
        )
        await _db(ctx, source_service.record_source, plan.run_id, worker_id, outcome, hit)
        attempted.add(url)
        checkpoint = {**checkpoint, "fetch": {"attempted": len(attempted)}}
        await save("fetch", checkpoint)
    return checkpoint


async def step_finish(
    ctx: dict[str, Any], plan: RunPlan, checkpoint: Checkpoint, save: Save, lost: asyncio.Event
) -> Checkpoint:
    counts = await _db(ctx, source_service.status_counts, plan.run_id)
    return {**checkpoint, "summary": counts}


StepHandler = Callable[
    [dict[str, Any], RunPlan, Checkpoint, Save, asyncio.Event], Awaitable[Checkpoint]
]
STEP_HANDLERS: dict[str, StepHandler] = {
    "search": step_search,
    "fetch": step_fetch,
    "finish": step_finish,
}


# --- the job --------------------------------------------------------------------------------


async def execute_run(ctx: dict[str, Any], run_id: str) -> str:
    """Work on one run. Returns a short outcome string (stored by ARQ as the job result)."""
    settings: Settings = ctx["settings"]
    worker_id: str = ctx["worker_id"]
    rid = uuid.UUID(run_id)
    run = await _db(ctx, run_service.claim_run, settings, rid, worker_id)
    if run is None:
        return "skipped"  # not queued, not due, or another worker has it

    checkpoint: Checkpoint = dict(run.checkpoint or {})
    done: list[str] = list(checkpoint.get("completed_steps", []))
    lost = asyncio.Event()
    keeper = asyncio.create_task(
        _keep_lease(ctx, rid, lost, interval=max(1.0, settings.run_lease_seconds / 3))
    )

    async def save(step: str, data: Checkpoint) -> None:
        await _db(ctx, run_service.save_checkpoint, settings, rid, worker_id, step, data)

    step = "start"
    try:
        build_pipeline(ctx)
        plan = await _db(ctx, source_service.load_run_plan, rid)
        for step in STEPS:
            if lost.is_set():
                raise LeaseLostError(f"lease on run {rid} was lost")
            if step in done:
                continue  # finished in an earlier attempt
            checkpoint = await STEP_HANDLERS[step](ctx, plan, checkpoint, save, lost)
            done.append(step)
            checkpoint = {**checkpoint, "completed_steps": list(done)}
            await save(step, checkpoint)
        await _db(ctx, run_service.complete_run, rid, worker_id)
        logger.info("run completed", extra={"run_id": run_id, "attempt": run.attempt})
        return "completed"
    except LeaseLostError:
        logger.warning("run lease lost; stopping", extra={"run_id": run_id})
        return "lease_lost"
    except RunPlanError as exc:
        # The approved plan is gone or altered: retrying can't help.
        logger.error("run plan check failed", extra={"run_id": run_id, "code": exc.code})
        return await _fail(ctx, rid, code=exc.code, message=str(exc), retryable=False)
    except Exception as exc:
        # Full details go to the log; the run stores only the step and the error type.
        logger.exception("run step failed", extra={"run_id": run_id, "step": step})
        return await _fail(
            ctx,
            rid,
            code="RUN_STEP_FAILED",
            message=f"Step '{step}' failed ({type(exc).__name__}).",
            retryable=True,
        )
    finally:
        keeper.cancel()


async def _fail(
    ctx: dict[str, Any], rid: uuid.UUID, *, code: str, message: str, retryable: bool
) -> str:
    try:
        requeued = await _db(
            ctx,
            run_service.fail_run,
            ctx["settings"],
            rid,
            ctx["worker_id"],
            code=code,
            message=message,
            retryable=retryable,
        )
    except LeaseLostError:
        return "lease_lost"
    return "retrying" if requeued else "failed"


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
