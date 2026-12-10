"""ARQ job functions for task runs.

``execute_run`` walks the steps ``search -> fetch -> extract -> format -> verify ->
finish`` for one run:

- **search**: the approved plan's search queries go to SearXNG; result URLs are
  normalised, de-duplicated and capped by the run's source budget.
- **fetch**: each candidate is read safely (SSRF guard, robots.txt, per-domain rate limit,
  headless Chromium, block detection, trafilatura) and recorded in ``captured_sources``;
  captured pages get citation ids [S1], [S2], ... A single bad page never fails the run.
- **extract**: the AI ``extractor`` proposes field values with quotes for each captured
  source; code keeps a value only if its quote is verbatim in the source (``quote_check``).
- **format**: the AI ``summarizer`` writes the report from supported claims, citing only
  [Sn]; PARE adds the Sources section. Drafts are checked by the Citation Guard; a rejected
  draft gets one more attempt with the violations, and is never stored.
- **verify**: the guard runs again on the accepted draft and the report is saved (a DB
  trigger checks citations and links once more).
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
from decimal import Decimal
from typing import Any

from app.ai.errors import ErrorClass
from app.ai.router import (
    AINotConfiguredError,
    AIProviderConfigError,
    AIRequestRejectedError,
    AllProvidersFailedError,
)
from app.core.config import Settings, get_settings
from app.core.db import get_session_factory
from app.domain import report_layout
from app.domain.citation_guard import Violation, check_report, cited_numbers
from app.domain.quote_check import check_claim
from app.fetch import rate_limit
from app.fetch.browser import PlaywrightBrowser
from app.fetch.fetcher import FetchOutcome, PageFetcher
from app.fetch.robots import RobotsCache
from app.models.enums import ModelRole, SourceStatus
from app.search.searxng import SearxngClient
from app.services import (
    change_service,
    report_service,
    run_service,
    schedule_service,
    source_service,
)
from app.services.ai_service import get_ai_service
from app.services.extraction_prompt import ExtractionReply, build_extraction_prompt
from app.services.report_prompt import ReportDraft, build_report_prompt
from app.services.report_service import CallMeta, ReportRejectedError
from app.services.run_service import LeaseLostError, RunCancelledError
from app.services.source_service import RunPlan, RunPlanError, SourceHit

logger = logging.getLogger("pare.worker")

STEPS: tuple[str, ...] = ("search", "fetch", "extract", "format", "verify", "finish")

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
    if "ai" not in ctx:
        ctx["ai"] = get_ai_service(settings)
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
    ctx: dict[str, Any],
    run_id: uuid.UUID,
    lost: asyncio.Event,
    interval: float,
    on_cancel: Callable[[], None] | None = None,
) -> None:
    """Heartbeat every ``interval`` seconds and check for a cancel more often.

    A lost lease sets ``lost`` (the steps stop at their next check). A cancel also calls
    ``on_cancel``, which interrupts the step in progress (a page load or an AI call).
    """
    settings: Settings = ctx["settings"]
    check = min(interval, settings.run_cancel_check_seconds)
    loop = asyncio.get_running_loop()
    next_beat = loop.time() + interval
    while True:
        await asyncio.sleep(check)
        try:
            if await _db(ctx, run_service.is_cancelled, run_id):
                raise RunCancelledError(f"run {run_id} was cancelled")
            if loop.time() >= next_beat:
                await _db(ctx, run_service.heartbeat, settings, run_id, ctx["worker_id"])
                next_beat = loop.time() + interval
        except LeaseLostError as exc:
            lost.set()
            if isinstance(exc, RunCancelledError) and on_cancel is not None:
                on_cancel()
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


class RunAbort(Exception):
    """The run can't succeed by retrying (the user must act): fail it, no retry."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _ai_abort(exc: Exception) -> RunAbort | None:
    if isinstance(exc, AINotConfiguredError):
        return RunAbort("AI_NOT_CONFIGURED", "No AI model is configured for this account.")
    if isinstance(exc, AIProviderConfigError):
        return RunAbort(
            "AI_PROVIDER_CONFIG_ERROR", "The AI provider rejected the request; check AI Providers."
        )
    return None


def _meta(result: Any, prompt_version: str) -> CallMeta:
    return CallMeta(
        prompt_version=prompt_version,
        call_id=result.call_id,
        provider_name=result.provider_name,
        model_identifier=result.model_identifier,
        est_cost_usd=result.est_cost_usd,
    )


def _plan_fields(plan: RunPlan) -> list[dict[str, Any]]:
    return [
        f.model_dump(
            include={"field_name", "field_description", "data_type", "extraction_instructions"}
        )
        for f in plan.content.data_fields
    ]


async def step_extract(
    ctx: dict[str, Any], plan: RunPlan, checkpoint: Checkpoint, save: Save, lost: asyncio.Event
) -> Checkpoint:
    settings: Settings = ctx["settings"]
    worker_id: str = ctx["worker_id"]
    fields = _plan_fields(plan)
    allowed = {f["field_name"] for f in fields}
    budget = plan.content.limits.max_ai_cost_usd
    deadline = plan.started_at + timedelta(minutes=plan.content.limits.max_execution_minutes)
    for source in await _db(ctx, report_service.sources_to_extract, plan.run_id):
        if lost.is_set():
            raise LeaseLostError("lease lost during extract")
        if datetime.now(UTC) >= deadline:
            checkpoint = {**checkpoint, "stop_reason": "TIME_LIMIT"}
            break
        if float(await _db(ctx, report_service.run_ai_cost, plan.run_id)) >= budget:
            checkpoint = {**checkpoint, "stop_reason": "AI_BUDGET"}
            break
        prompt = build_extraction_prompt(
            objective=plan.content.objective_summary,
            fields=fields,
            title=source.title,
            url=source.final_url or source.url,
            text=source.text,
            max_chars=settings.extract_max_source_chars,
        )
        try:
            result = await asyncio.to_thread(
                ctx["ai"].complete_structured,
                owner_id=plan.owner_id,
                schema=ExtractionReply,
                messages=prompt.messages,
                role=ModelRole.EXTRACTOR,
                max_output_tokens=settings.extract_max_output_tokens,
                temperature=0,
                timeout_seconds=settings.ai_step_timeout_seconds,
            )
        except (AllProvidersFailedError, AIRequestRejectedError) as exc:
            unusable = isinstance(exc, AIRequestRejectedError) or (
                exc.error_class is ErrorClass.INVALID_RESPONSE
            )
            if not unusable:
                raise  # transient: the step fails and the run retries
            code = (
                "INVALID_REPLY"
                if exc.error_class is ErrorClass.INVALID_RESPONSE
                else "REQUEST_REJECTED"
            )
            await _db(
                ctx,
                report_service.record_extraction,
                plan.run_id,
                worker_id,
                source,
                meta=CallMeta(prompt_version=prompt.prompt_version),
                error_code=code,
                truncated=prompt.truncated,
            )
            continue
        except Exception as exc:
            if abort := _ai_abort(exc):
                raise abort from exc
            raise
        claims = []
        for proposed in result.data.claims:
            claim = proposed.model_dump()
            check = check_claim(
                field_name=claim["field_name"],
                value=claim["value"],
                quote=claim["quote"],
                source_text=source.text,
                allowed_fields=allowed,
            )
            claims.append((claim, check))
        await _db(
            ctx,
            report_service.record_extraction,
            plan.run_id,
            worker_id,
            source,
            meta=_meta(result, prompt.prompt_version),
            claims=claims,
            truncated=prompt.truncated,
        )
    return checkpoint


async def step_format(
    ctx: dict[str, Any], plan: RunPlan, checkpoint: Checkpoint, save: Save, lost: asyncio.Event
) -> Checkpoint:
    settings: Settings = ctx["settings"]
    claims = await _db(ctx, report_service.supported_claims, plan.run_id)
    captured = await _db(ctx, report_service.captured_map, plan.run_id)
    guard_map = {n: (ref.url, ref.final_url) for n, ref in captured.items()}
    field_names = [f.field_name for f in plan.content.data_fields]
    state = dict(checkpoint.get("format") or {})
    rejections: list[list[dict[str, str]]] = list(state.get("rejections", []))

    counts = await _db(ctx, report_service.claim_counts, plan.run_id)

    if not claims:
        # Nothing verified: PARE writes the report itself, no AI call.
        title, body = plan.content.title, report_layout.no_findings_body(field_names, counts)
        sources = report_service.sources_section(captured, [])
        draft = {"title": title, "body": body, "sources": sources, "cited": [], "meta": None}
        return {**checkpoint, "format": {"draft": draft, "rejections": rejections}}

    cited_sources = sorted({int(c["source"][1:]) for c in claims})
    source_list = [
        {"id": f"S{n}", "title": report_service.safe_title(captured[n].title, captured[n].url)}
        for n in cited_sources
        if n in captured
    ]
    entities = report_layout.entity_count(claims)
    table_shown = report_layout.shows_comparison_table(claims, field_names)
    while len(rejections) < settings.report_max_format_attempts:
        if lost.is_set():
            raise LeaseLostError("lease lost during format")
        prompt = build_report_prompt(
            objective=plan.content.objective_summary,
            fields=field_names,
            findings=claims,
            sources=source_list,
            violations=rejections[-1] if rejections else None,
            entity_count=entities,
            comparison_table_shown=table_shown,
        )
        try:
            result = await asyncio.to_thread(
                ctx["ai"].complete_structured,
                owner_id=plan.owner_id,
                schema=ReportDraft,
                messages=prompt.messages,
                role=ModelRole.SUMMARIZER,
                max_output_tokens=settings.report_max_output_tokens,
                temperature=0.2,
                timeout_seconds=settings.ai_step_timeout_seconds,
            )
        except Exception as exc:
            if abort := _ai_abort(exc):
                raise abort from exc
            raise
        draft_data: ReportDraft = result.data
        title = " ".join(draft_data.title.split())
        body = report_layout.compose_body(
            executive_summary=draft_data.executive_summary,
            key_takeaways=draft_data.key_takeaways,
            claims=claims,
            fields=field_names,
            counts=counts,
        )
        heading_body = f"# {title}\n\n{body}"
        numbers = [n for n in cited_numbers(heading_body) if n in captured]
        sources = report_service.sources_section(captured, numbers)
        violations = check_report(heading_body, sources, guard_map, require_citation=True)
        violations += [
            Violation("UNCITED_FINDING", takeaway)
            for takeaway in report_layout.uncited_takeaways(draft_data.key_takeaways)
        ]
        if not violations:
            meta = _meta(result, prompt.prompt_version)
            draft = {
                "title": title,
                "body": body,
                "sources": sources,
                "cited": numbers,
                "meta": {
                    "prompt_version": meta.prompt_version,
                    "call_id": str(meta.call_id) if meta.call_id else None,
                    "provider_name": meta.provider_name,
                    "model_identifier": meta.model_identifier,
                    "est_cost_usd": str(meta.est_cost_usd)
                    if meta.est_cost_usd is not None
                    else None,
                },
            }
            return {**checkpoint, "format": {"draft": draft, "rejections": rejections}}
        # Rejected: never stored as a report; only the violation codes are kept.
        rejections.append([v.as_dict() for v in violations])
        logger.warning(
            "report draft rejected by citation guard",
            extra={"run_id": str(plan.run_id), "codes": sorted({v.code for v in violations})},
        )
        checkpoint = {**checkpoint, "format": {"rejections": rejections}}
        await save("format", checkpoint)
    raise RunAbort(
        "REPORT_REJECTED",
        f"Every report draft failed the citation check ({len(rejections)} attempts).",
    )


async def step_verify(
    ctx: dict[str, Any], plan: RunPlan, checkpoint: Checkpoint, save: Save, lost: asyncio.Event
) -> Checkpoint:
    existing = await _db(ctx, report_service.existing_report, plan.run_id)
    if existing is not None:  # saved before a crash
        return {**checkpoint, "report_id": str(existing.id)}
    draft = (checkpoint.get("format") or {}).get("draft")
    if not draft:
        raise RunAbort("REPORT_REJECTED", "No accepted report draft to verify.")
    captured = await _db(ctx, report_service.captured_map, plan.run_id)
    guard_map = {n: (ref.url, ref.final_url) for n, ref in captured.items()}
    heading_body = f"# {draft['title']}\n\n{draft['body']}"
    claims_exist = bool(draft["cited"])
    violations = check_report(
        heading_body, draft["sources"], guard_map, require_citation=claims_exist
    )
    if violations:
        raise RunAbort("REPORT_REJECTED", "The report failed the final citation check.")
    meta_raw = draft.get("meta") or {}
    meta = CallMeta(
        prompt_version=meta_raw.get("prompt_version") or "pare-no-findings",
        call_id=uuid.UUID(meta_raw["call_id"]) if meta_raw.get("call_id") else None,
        provider_name=meta_raw.get("provider_name"),
        model_identifier=meta_raw.get("model_identifier"),
        est_cost_usd=Decimal(meta_raw["est_cost_usd"]) if meta_raw.get("est_cost_usd") else None,
    )
    content = report_service.compose_report(draft["title"], draft["body"], draft["sources"])
    try:
        report = await _db(
            ctx,
            report_service.save_report,
            plan.run_id,
            ctx["worker_id"],
            title=draft["title"],
            content=content,
            cited=list(draft["cited"]),
            meta=meta,
        )
    except ReportRejectedError as exc:
        raise RunAbort("REPORT_REJECTED", "The database refused the report.") from exc
    return {**checkpoint, "report_id": str(report.id)}


async def step_finish(
    ctx: dict[str, Any], plan: RunPlan, checkpoint: Checkpoint, save: Save, lost: asyncio.Event
) -> Checkpoint:
    counts = await _db(ctx, source_service.status_counts, plan.run_id)
    claims = await _db(ctx, report_service.claim_counts, plan.run_id)
    return {**checkpoint, "summary": {**counts, "claims": claims}}


StepHandler = Callable[
    [dict[str, Any], RunPlan, Checkpoint, Save, asyncio.Event], Awaitable[Checkpoint]
]
STEP_HANDLERS: dict[str, StepHandler] = {
    "search": step_search,
    "fetch": step_fetch,
    "extract": step_extract,
    "format": step_format,
    "verify": step_verify,
    "finish": step_finish,
}


# --- the job --------------------------------------------------------------------------------


async def _record_changes(ctx: dict[str, Any], run_id: uuid.UUID) -> None:
    """Store what changed since the previous completed run. The run is already complete, so
    nothing here can fail it: errors are only logged."""
    try:
        await _db(ctx, change_service.generate, ctx["ai"], ctx["settings"], run_id)
    except Exception:
        logger.exception("run change summary failed", extra={"run_id": str(run_id)})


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
    cancelled = False
    work: asyncio.Task[None] | None = None

    def on_cancel() -> None:
        # The user cancelled: stop the step in progress now rather than at its next check.
        nonlocal cancelled
        cancelled = True
        if work is not None:
            work.cancel()

    keeper = asyncio.create_task(
        _keep_lease(
            ctx, rid, lost, interval=max(1.0, settings.run_lease_seconds / 3), on_cancel=on_cancel
        )
    )

    async def save(step: str, data: Checkpoint) -> None:
        await _db(ctx, run_service.save_checkpoint, settings, rid, worker_id, step, data)

    step = "start"

    async def run_steps() -> None:
        nonlocal step, checkpoint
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

    try:
        build_pipeline(ctx)
        work = asyncio.create_task(run_steps())
        if cancelled:  # cancelled before the steps started
            work.cancel()
        await work
        logger.info("run completed", extra={"run_id": run_id, "attempt": run.attempt})
        await _record_changes(ctx, rid)
        return "completed"
    except asyncio.CancelledError:
        if not cancelled:
            # ARQ stopped the job (timeout or shutdown): the lease expires; recovery retries.
            raise
        logger.info("run cancelled; stopped", extra={"run_id": run_id, "step": step})
        return "cancelled"
    except RunCancelledError:
        logger.info("run cancelled; stopped", extra={"run_id": run_id, "step": step})
        return "cancelled"
    except LeaseLostError:
        logger.warning("run lease lost; stopping", extra={"run_id": run_id})
        return "lease_lost"
    except (RunPlanError, RunAbort) as exc:
        # The approved plan is gone or altered, the AI setup needs the user, or the report
        # was rejected: retrying can't help.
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
    except RunCancelledError:
        return "cancelled"
    except LeaseLostError:
        return "lease_lost"
    return "retrying" if requeued else "failed"


async def sweep(ctx: dict[str, Any]) -> dict[str, int]:
    """Recover runs of lost workers, queue due scheduled runs, then (re)send job messages
    Redis doesn't have (including the scheduled runs just queued)."""
    settings: Settings = ctx["settings"]
    recovered = await _db(ctx, run_service.recover_runs, settings)
    scheduled = await _db(ctx, schedule_service.enqueue_due_schedules, settings)
    requests = await _db(ctx, run_service.runs_needing_enqueue, settings)
    sent = 0
    for req in requests:
        await ctx["redis"].enqueue_job(
            "execute_run", str(req.run_id), _job_id=req.job_id, _defer_until=req.defer_until
        )
        if await _db(ctx, run_service.mark_enqueued, req.run_id, req.job_id):
            sent += 1
    result = {
        "requeued": recovered.requeued,
        "failed": recovered.failed,
        "scheduled": scheduled.queued,
        "schedule_skipped": scheduled.skipped,
        "schedule_stopped": scheduled.stopped,
        "enqueued": sent,
    }
    if any(result.values()):
        logger.info("sweep", extra=result)
    return result
