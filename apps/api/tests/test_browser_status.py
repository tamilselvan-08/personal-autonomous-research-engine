"""Browser Manager status on real PostgreSQL: the user's own domain cooldowns and recent
source outcomes (never another account's domains, never URLs), worker health from Redis,
and the fetch settings."""

from datetime import timedelta

import pytest

from app.api.v1.routes import browser as browser_routes
from app.fetch.fetcher import FetchOutcome
from app.models import DomainRateLimit
from app.models.enums import SourceStatus
from app.services import browser_status_service, run_service, source_service
from app.services.run_service import utcnow
from app.services.source_service import SourceHit
from tests.ai_helpers import API
from tests.test_task_runs import _create


@pytest.fixture
def health(app):  # type: ignore[no-untyped-def]
    """Replace Redis: ``health.value`` is what the reader returns (or raises)."""

    class Health:
        value: object = (False, None, None)

    def reader(settings):  # type: ignore[no-untyped-def]
        if isinstance(Health.value, Exception):
            raise Health.value
        return Health.value

    app.dependency_overrides[browser_routes.get_health_reader] = lambda: reader
    yield Health
    app.dependency_overrides.pop(browser_routes.get_health_reader, None)


def _status(client, **params):  # type: ignore[no-untyped-def]
    response = client.get(f"{API}/browser/status", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _record(factory, run_id, url: str, status: SourceStatus, at) -> None:  # type: ignore[no-untyped-def]
    text = "page text" if status is SourceStatus.CAPTURED else None
    outcome = FetchOutcome(
        status,
        url,
        final_url=url,
        text=text,
        content_hash="a" * 64 if text else None,
        reason=None if text else f"FAKE_{status.value.upper()}",
    )
    with factory() as db:
        source_service.record_source(db, run_id, "w1", outcome, SourceHit(url), now=at)


def _slot(factory, domain: str, seconds: float) -> None:  # type: ignore[no-untyped-def]
    with factory() as db:
        db.merge(
            DomainRateLimit(domain=domain, next_allowed_at=utcnow() + timedelta(seconds=seconds))
        )
        db.commit()


@pytest.fixture
def fetched(approved, factory, settings):  # type: ignore[no-untyped-def]
    """A running run of the user's that read pages on a few domains (and one 30 h ago)."""
    run = _create(factory, settings, approved)
    with factory() as db:
        assert run_service.claim_run(db, settings, run.id, "w1") is not None
    now = utcnow()
    _record(factory, run.id, "https://www.acme.co.uk/about", SourceStatus.CAPTURED, now)
    _record(factory, run.id, "https://news.acme.co.uk/funding", SourceStatus.CAPTURED, now)
    _record(factory, run.id, "https://acme.co.uk/broken", SourceStatus.FAILED, now)
    _record(factory, run.id, "https://paywall.example.org/x", SourceStatus.BLOCKED, now)
    _record(factory, run.id, "https://robots.example.net/y", SourceStatus.ROBOTS_DISALLOWED, now)
    _record(
        factory,
        run.id,
        "https://old.example.com/z",
        SourceStatus.CAPTURED,
        now - timedelta(hours=30),
    )
    return run


def test_recent_sources_grouped_by_registrable_domain(fetched, auth_client, health) -> None:  # type: ignore[no-untyped-def]
    body = _status(auth_client)
    recent = body["recent"]
    assert recent["window_hours"] == 24 and recent["truncated"] is False
    assert recent["totals"] == {
        "captured": 2,
        "blocked": 1,
        "robots_disallowed": 1,
        "unsafe_url": 0,
        "skipped": 0,
        "failed": 1,
    }
    domains = {d["domain"]: d for d in recent["domains"]}
    assert set(domains) == {
        "acme.co.uk",
        "example.org",
        "example.net",
    }  # old.example.com is outside 24 h
    acme = domains["acme.co.uk"]
    assert (acme["total"], acme["captured"], acme["failed"]) == (3, 2, 1)
    assert recent["domains"][0]["domain"] == "acme.co.uk"  # busiest first
    assert domains["example.org"]["blocked"] == 1
    assert domains["example.net"]["robots_disallowed"] == 1

    week = _status(auth_client, window_hours=168)["recent"]
    assert {d["domain"] for d in week["domains"]} >= {"example.com"}
    assert week["totals"]["captured"] == 3


def test_status_never_returns_urls_or_page_text(fetched, auth_client, health) -> None:  # type: ignore[no-untyped-def]
    response = auth_client.get(f"{API}/browser/status")
    assert "https://" not in response.text and "/about" not in response.text
    assert "page text" not in response.text


def test_cooldowns_only_for_the_users_own_domains(
    fetched, auth_client, other_client, factory, health
) -> None:  # type: ignore[no-untyped-def]
    _slot(factory, "acme.co.uk", 30)  # the user's own domain, cooling down
    _slot(factory, "example.org", -5)  # the user's, but already allowed again
    _slot(factory, "someone-elses-site.io", 30)  # only another account fetched this one
    cooldowns = _status(auth_client)["cooldowns"]
    assert [c["domain"] for c in cooldowns] == ["acme.co.uk"]
    assert 0 < cooldowns[0]["seconds_remaining"] <= 30

    # Another user sees neither this user's domains nor their stats.
    other = _status(other_client)
    assert other["cooldowns"] == [] and other["recent"]["domains"] == []
    assert sum(other["recent"]["totals"].values()) == 0


def test_user_run_counts_and_fetch_settings(
    fetched, auth_client, other_client, settings, health
) -> None:  # type: ignore[no-untyped-def]
    body = _status(auth_client)
    assert body["runs"] == {"queued": 0, "running": 1}
    assert _status(other_client)["runs"] == {"queued": 0, "running": 0}
    config = body["config"]
    assert config["fetch_domain_interval_seconds"] == settings.fetch_domain_interval_seconds
    assert config["fetch_user_agent"] == settings.fetch_user_agent
    assert config["fetch_allowed_ports"] == settings.fetch_allowed_ports
    assert config["run_cancel_check_seconds"] == settings.run_cancel_check_seconds
    assert "redis_url" not in config and "searxng_url" not in config


def test_worker_health_from_the_redis_key(auth_client, settings, health) -> None:  # type: ignore[no-untyped-def]
    interval = settings.worker_health_check_seconds
    health.value = (
        True,
        (interval + 1 - 4) * 1000,
        b"Dec-10 10:00:00 j_complete=7 j_failed=0 j_retried=0 j_ongoing=2 queued=5",
    )
    worker = _status(auth_client)["worker"]
    assert worker["status"] == "online"
    assert (worker["jobs_ongoing"], worker["queued_jobs"]) == (2, 5)
    assert worker["last_seen_at"] is not None

    health.value = (False, None, None)
    worker = _status(auth_client)["worker"]
    assert worker["status"] == "offline" and worker["last_seen_at"] is None

    health.value = ConnectionError("redis down")
    worker = _status(auth_client)["worker"]
    assert worker["status"] == "unknown" and "Redis" in worker["detail"]


def test_last_seen_is_derived_from_the_key_ttl(settings) -> None:
    now = utcnow()
    interval = settings.worker_health_check_seconds
    worker = browser_status_service.worker_health(
        settings, lambda s: (True, (interval + 1 - 10) * 1000, b""), now
    )
    assert worker.last_seen_at is not None
    assert abs((now - worker.last_seen_at).total_seconds() - 10) < 0.01
    assert worker.jobs_ongoing is None  # unparseable record: counts unknown, still online


def test_recent_rows_are_capped(fetched, auth_client, health, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(browser_status_service, "MAX_RECENT_ROWS", 2)
    recent = _status(auth_client)["recent"]
    assert recent["truncated"] is True
    assert sum(recent["totals"].values()) == 2


def test_window_bounds_and_auth(auth_client, client, health) -> None:  # type: ignore[no-untyped-def]
    assert auth_client.get(f"{API}/browser/status", params={"window_hours": 0}).status_code == 422
    assert auth_client.get(f"{API}/browser/status", params={"window_hours": 169}).status_code == 422
    assert client.get(f"{API}/browser/status").status_code == 401
