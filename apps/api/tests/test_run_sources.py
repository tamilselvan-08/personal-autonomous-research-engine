"""Runs gather sources: search -> fetch -> finish on real PostgreSQL, with a fake searcher
and fetcher (no network, no browser). Citation ids are stable across crashes and retries."""

import asyncio
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.fetch.fetcher import FetchOutcome
from app.jobs import runs
from app.models import CapturedSource, ResearchPlan, TaskRun
from app.models.enums import SourceStatus
from app.services import run_service, source_service
from app.services.run_service import utcnow
from app.services.source_service import RunPlanError, SourceHit
from tests.run_fakes import FakeFetcher, FakeSearcher, page_text
from tests.test_task_runs import _create, _ctx, _expire_lease, _state

# The fixture plan has two plain queries ("Bengaluru AI startups", "AI startups Bangalore
# funding") and one per-entity template ("{company_name} funding round") left for later.
PLAIN_QUERIES = ["Bengaluru AI startups", "AI startups Bangalore funding"]


def _sources(factory, run_id) -> list[CapturedSource]:  # type: ignore[no-untyped-def]
    with factory() as db:
        return list(
            db.scalars(
                select(CapturedSource)
                .where(CapturedSource.run_id == run_id)
                .order_by(CapturedSource.fetched_at, CapturedSource.citation_number)
            )
        )


def _cited(factory, run_id) -> dict[str, str]:  # type: ignore[no-untyped-def]
    """citation id -> url, for captured sources."""
    return {
        s.citation_id: s.url for s in _sources(factory, run_id) if s.citation_number is not None
    }


def test_run_searches_fetches_and_numbers_sources(approved, factory, settings) -> None:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)
    searcher = FakeSearcher(per_query=3)
    fetcher = FakeFetcher(
        statuses={
            "site2.example.com": SourceStatus.BLOCKED,
            "site3.": SourceStatus.ROBOTS_DISALLOWED,
        }
    )
    ctx = _ctx(factory, settings, searcher=searcher, fetcher=fetcher)
    assert asyncio.run(runs.execute_run(ctx, str(run.id))) == "completed"

    assert searcher.calls == PLAIN_QUERIES  # templates with {placeholders} are not searched
    assert len(fetcher.calls) == 6 and len(set(fetcher.calls)) == 6
    sources = _sources(factory, run.id)
    assert len(sources) == 6
    captured = [s for s in sources if s.status == "captured"]
    assert [s.citation_id for s in captured] == ["S1", "S2"]  # capture order
    assert captured[0].url == "https://site1.example.com/bengaluru-ai-startups"
    assert captured[0].extracted_text == page_text(captured[0].url)
    assert captured[0].search_query == "Bengaluru AI startups" and captured[0].search_rank == 1
    assert captured[0].method == "browser" and captured[0].text_chars == len(
        page_text(captured[0].url)
    )
    for s in sources:
        if s.status != "captured":
            assert s.citation_number is None and s.extracted_text is None and s.reason
    done, _ = _state(factory, run.id)
    assert done.checkpoint["summary"] == {
        "captured": 2,
        "blocked": 2,
        "robots_disallowed": 2,
        "unsafe_url": 0,
        "skipped": 0,
        "failed": 0,
        "claims": {"supported": 0, "unsupported": 0, "extraction_failed": 0},
    }
    assert done.checkpoint["search"]["done_queries"] == PLAIN_QUERIES


def test_source_budget_caps_candidates(approved, factory, settings, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(settings, "run_max_sources", 4)
    run = _create(factory, settings, approved)
    fetcher = FakeFetcher()
    ctx = _ctx(factory, settings, searcher=FakeSearcher(per_query=3), fetcher=fetcher)
    assert asyncio.run(runs.execute_run(ctx, str(run.id))) == "completed"
    assert len(fetcher.calls) == 4
    assert list(_cited(factory, run.id)) == ["S1", "S2", "S3", "S4"]


def test_crash_mid_fetch_resumes_without_refetching_or_renumbering(
    approved, factory, settings
) -> None:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)

    class Crash(BaseException):  # not an Exception: the worker process "dies"
        pass

    def die_on_fourth(url: str, n: int) -> None:
        if n == 4:
            raise Crash

    first = FakeFetcher(on_fetch=die_on_fourth)
    ctx = _ctx(factory, settings, worker_id="w1", fetcher=first)
    with pytest.raises(Crash):
        asyncio.run(runs.execute_run(ctx, str(run.id)))
    before = _cited(factory, run.id)
    assert list(before) == ["S1", "S2", "S3"]

    _expire_lease(factory, run.id)
    with factory() as db:
        assert run_service.recover_runs(db, settings).requeued == 1

    searcher = FakeSearcher()
    second = FakeFetcher()
    ctx = _ctx(factory, settings, worker_id="w2", searcher=searcher, fetcher=second)
    assert asyncio.run(runs.execute_run(ctx, str(run.id))) == "completed"
    assert searcher.calls == []  # search had finished before the crash
    assert set(second.calls).isdisjoint(set(first.calls[:3]))  # nothing fetched twice
    after = _cited(factory, run.id)
    assert {k: after[k] for k in before} == before  # earlier ids unchanged
    assert list(after) == ["S1", "S2", "S3", "S4", "S5", "S6"]
    assert _state(factory, run.id)[0].attempt == 2


def test_searxng_down_retries_then_fails(approved, factory, settings) -> None:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)
    searcher = FakeSearcher(fail_on=lambda query, n: True)
    ctx = _ctx(factory, settings, searcher=searcher)
    assert asyncio.run(runs.execute_run(ctx, str(run.id))) == "retrying"
    retry, _ = _state(factory, run.id)
    assert retry.error_code == "RUN_STEP_FAILED" and "search" in retry.error_message
    assert "SearchUnavailableError" in retry.error_message
    for _ in range(2, settings.run_max_attempts + 1):
        with factory() as db:
            db.execute(update(TaskRun).where(TaskRun.id == run.id).values(scheduled_for=utcnow()))
            db.commit()
        outcome = asyncio.run(runs.execute_run(ctx, str(run.id)))
    assert outcome == "failed" and _state(factory, run.id)[0].status == "failed"


def test_search_progress_survives_a_failure(approved, factory, settings) -> None:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)
    flaky = FakeSearcher(fail_on=lambda query, n: n == 2)
    ctx = _ctx(factory, settings, searcher=flaky)
    assert asyncio.run(runs.execute_run(ctx, str(run.id))) == "retrying"
    assert _state(factory, run.id)[0].checkpoint["search"]["done_queries"] == PLAIN_QUERIES[:1]
    with factory() as db:
        db.execute(update(TaskRun).where(TaskRun.id == run.id).values(scheduled_for=utcnow()))
        db.commit()
    healthy = FakeSearcher()
    ctx = _ctx(factory, settings, searcher=healthy)
    assert asyncio.run(runs.execute_run(ctx, str(run.id))) == "completed"
    assert healthy.calls == PLAIN_QUERIES[1:]


def test_one_bad_page_does_not_fail_the_run(approved, factory, settings) -> None:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)

    def explode(url: str, n: int) -> None:
        if n == 2:
            raise RuntimeError("browser crashed")

    ctx = _ctx(
        factory, settings, searcher=FakeSearcher(per_query=2), fetcher=FakeFetcher(on_fetch=explode)
    )
    assert asyncio.run(runs.execute_run(ctx, str(run.id))) == "completed"
    failed = [s for s in _sources(factory, run.id) if s.status == "failed"]
    assert len(failed) == 1 and failed[0].reason == "FETCH_ERROR:RuntimeError"
    assert list(_cited(factory, run.id)) == ["S1", "S2", "S3"]


def test_time_budget_stops_fetching(approved, factory, settings) -> None:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)
    with factory() as db:
        assert run_service.claim_run(db, settings, run.id, "w1") is not None
        # Pretend the run started long ago: the plan's 90-minute budget is used up.
        db.execute(
            update(TaskRun)
            .where(TaskRun.id == run.id)
            .values(started_at=utcnow() - timedelta(minutes=91))
        )
        db.commit()
    with factory() as db:
        plan = source_service.load_run_plan(db, run.id)
    fetcher = FakeFetcher()
    ctx = _ctx(factory, settings, fetcher=fetcher)
    saved: list[dict] = []

    async def save(step: str, data: dict) -> None:
        saved.append(data)

    checkpoint = {"search": {"done_queries": [], "candidates": [{"url": "https://a.com/"}]}}
    result = asyncio.run(runs.step_fetch(ctx, plan, checkpoint, save, asyncio.Event()))
    assert fetcher.calls == [] and result["stop_reason"] == "TIME_LIMIT"


def test_altered_plan_fails_the_run_without_retry(approved, factory, settings) -> None:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)
    with factory() as db:
        db.execute(text("ALTER TABLE research_plans DISABLE TRIGGER USER"))
        db.execute(
            update(ResearchPlan).where(ResearchPlan.id == run.plan_id).values(content_hash="b" * 64)
        )
        db.execute(text("ALTER TABLE research_plans ENABLE TRIGGER USER"))
        db.commit()
    assert asyncio.run(runs.execute_run(_ctx(factory, settings), str(run.id))) == "failed"
    failed, _ = _state(factory, run.id)
    assert failed.error_code == "RUN_PLAN_ALTERED" and failed.status == "failed"


def test_load_run_plan_for_missing_run(factory) -> None:  # type: ignore[no-untyped-def]
    with factory() as db, pytest.raises(RunPlanError):
        source_service.load_run_plan(db, uuid.uuid4())


# --- database guarantees ----------------------------------------------------------------------


def _captured_run(approved, factory, settings) -> TaskRun:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)
    ctx = _ctx(factory, settings, searcher=FakeSearcher(per_query=1))
    assert asyncio.run(runs.execute_run(ctx, str(run.id))) == "completed"
    return run


@pytest.mark.parametrize(
    "values",
    [
        {"extracted_text": "rewritten"},
        {"citation_number": 9},
        {"url": "https://elsewhere.example/"},
        {"content_hash": "c" * 64},
    ],
)
def test_captured_sources_are_immutable(approved, factory, settings, values) -> None:  # type: ignore[no-untyped-def]
    run = _captured_run(approved, factory, settings)
    with factory() as db:
        with pytest.raises(DBAPIError, match="immutable"):
            db.execute(
                update(CapturedSource).where(CapturedSource.run_id == run.id).values(**values)
            )
            db.flush()
        db.rollback()


def test_database_rejects_inconsistent_sources(approved, factory, settings) -> None:  # type: ignore[no-untyped-def]
    run = _captured_run(approved, factory, settings)
    base = {
        "run_id": run.id,
        "task_id": run.task_id,
        "owner_id": run.owner_id,
        "method": "browser",
    }
    bad_rows = [
        # duplicate citation number within the run
        dict(
            base,
            url="https://x.example/1",
            status="captured",
            citation_number=1,
            extracted_text="t",
            content_hash="a" * 64,
        ),
        # captured without text / hash
        dict(base, url="https://x.example/2", status="captured", citation_number=7),
        # blocked with a citation number
        dict(base, url="https://x.example/3", status="blocked", reason="X", citation_number=8),
        # not captured and no reason
        dict(base, url="https://x.example/4", status="failed"),
        # bad hash
        dict(
            base,
            url="https://x.example/5",
            status="captured",
            citation_number=9,
            extracted_text="t",
            content_hash="XYZ",
        ),
        # same URL twice in a run
        dict(base, url=_sources(factory, run.id)[0].url, status="failed", reason="X"),
    ]
    for i, row in enumerate(bad_rows):
        with factory() as db:
            db.add(CapturedSource(**row))
            try:
                db.commit()
            except IntegrityError:
                continue
            pytest.fail(f"bad row {i} was accepted: {row}")


def test_record_source_requires_the_lease(approved, factory, settings) -> None:  # type: ignore[no-untyped-def]
    run = _create(factory, settings, approved)
    outcome = FetchOutcome(SourceStatus.FAILED, "https://x.example/", reason="X")
    with factory() as db, pytest.raises(run_service.LeaseLostError):
        source_service.record_source(
            db, run.id, "not-the-owner", outcome, SourceHit("https://x.example/")
        )


def test_cascade_delete_with_the_run(approved, factory, settings) -> None:  # type: ignore[no-untyped-def]
    run = _captured_run(approved, factory, settings)
    assert _sources(factory, run.id)
    with factory() as db:
        db.execute(text("DELETE FROM task_runs WHERE id = :id"), {"id": run.id})
        db.commit()
    assert _sources(factory, run.id) == []
