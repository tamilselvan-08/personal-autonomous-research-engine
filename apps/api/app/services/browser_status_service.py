"""Read-only status for the Browser Manager page.

- **Worker:** the ARQ worker refreshes a health-check key in Redis every
  ``worker_health_check_seconds``; present means online. Redis is asked with a short
  timeout and no retries, and an unreachable Redis reports ``unknown`` instead of failing.
- **Cooldowns:** ``domain_rate_limits`` is shared by every account, so only domains this
  user's own runs fetched in the window are shown.
- **Recent sources:** this user's ``captured_sources`` in the window, grouped by the same
  registrable domain (eTLD+1) the rate limiter uses. Counts only: no URLs, no page text.
"""

import re
import uuid
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.fetch.rate_limit import domain_key
from app.models import CapturedSource, DomainRateLimit, TaskRun
from app.models.enums import RunStatus, SourceStatus
from app.schemas.browser import (
    BrowserStatusOut,
    CooldownOut,
    DomainStatsOut,
    FetchConfigOut,
    RecentSourcesOut,
    UserRunsOut,
    WorkerOut,
)

HEALTH_CHECK_KEY = "arq:queue:health-check"  # arq default queue name + ":health-check"
MAX_RECENT_ROWS = 5000
MAX_DOMAINS = 50
_STATUSES = [s.value for s in SourceStatus]

# (key exists, remaining ttl in ms, value) -- or raises when Redis can't be reached.
HealthReader = Callable[[Settings], tuple[bool, int | None, bytes | None]]


def read_health_key(settings: Settings) -> tuple[bool, int | None, bytes | None]:
    import redis  # arq's dependency

    client = redis.Redis.from_url(
        settings.redis_url, socket_connect_timeout=2, socket_timeout=2, retry_on_timeout=False
    )
    try:
        value = client.get(HEALTH_CHECK_KEY)
        if value is None:
            return False, None, None
        ttl = client.pttl(HEALTH_CHECK_KEY)
        return True, ttl if isinstance(ttl, int) and ttl >= 0 else None, value
    finally:
        client.close()


def _count(value: bytes | None, name: str) -> int | None:
    match = re.search(rf"\b{name}=(\d+)", (value or b"").decode("utf-8", "replace"))
    return int(match.group(1)) if match else None


def worker_health(settings: Settings, reader: HealthReader, now: datetime) -> WorkerOut:
    try:
        exists, ttl_ms, value = reader(settings)
    except Exception:
        return WorkerOut(status="unknown", detail="Redis could not be reached.")
    if not exists:
        return WorkerOut(
            status="offline",
            detail=f"No worker has reported in the last {settings.worker_health_check_seconds} s.",
        )
    last_seen = None
    if ttl_ms is not None:
        # arq writes the key with a ttl of (interval + 1) s, so its age is what has elapsed.
        age = max(0.0, settings.worker_health_check_seconds + 1 - ttl_ms / 1000)
        last_seen = now - timedelta(seconds=age)
    return WorkerOut(
        status="online",
        last_seen_at=last_seen,
        jobs_ongoing=_count(value, "j_ongoing"),
        queued_jobs=_count(value, "queued"),
        detail="A worker is running.",
    )


def fetch_config(settings: Settings) -> FetchConfigOut:
    return FetchConfigOut(**{name: getattr(settings, name) for name in FetchConfigOut.model_fields})


def _user_runs(db: Session, owner_id: uuid.UUID) -> UserRunsOut:
    counts = dict(
        db.execute(
            select(TaskRun.status, func.count())
            .where(
                TaskRun.owner_id == owner_id,
                TaskRun.status.in_([RunStatus.QUEUED.value, RunStatus.RUNNING.value]),
            )
            .group_by(TaskRun.status)
        ).all()
    )
    return UserRunsOut(
        queued=counts.get(RunStatus.QUEUED.value, 0), running=counts.get(RunStatus.RUNNING.value, 0)
    )


def _recent(
    db: Session, owner_id: uuid.UUID, window_hours: int, now: datetime
) -> tuple[RecentSourcesOut, list[str]]:
    """The window's stats, and every domain the user's runs touched in it."""
    since = now - timedelta(hours=window_hours)
    rows = db.execute(
        select(CapturedSource.url, CapturedSource.status, CapturedSource.fetched_at)
        .where(CapturedSource.owner_id == owner_id, CapturedSource.fetched_at >= since)
        .order_by(CapturedSource.fetched_at.desc())
        .limit(MAX_RECENT_ROWS + 1)
    ).all()
    truncated = len(rows) > MAX_RECENT_ROWS
    rows = rows[:MAX_RECENT_ROWS]
    totals = Counter({s: 0 for s in _STATUSES})
    per_domain: dict[str, Counter[str]] = {}
    last: dict[str, datetime] = {}
    for url, status, fetched_at in rows:
        domain = domain_key(url) or "unknown"
        totals[status] += 1
        per_domain.setdefault(domain, Counter())[status] += 1
        last[domain] = max(last.get(domain, fetched_at), fetched_at)
    ranked = sorted(
        per_domain, key=lambda d: (-sum(per_domain[d].values()), -last[d].timestamp(), d)
    )
    domains = [
        DomainStatsOut(
            domain=d,
            total=sum(per_domain[d].values()),
            **{s: per_domain[d][s] for s in _STATUSES},
            last_fetched_at=last[d],
        )
        for d in ranked[:MAX_DOMAINS]
    ]
    out = RecentSourcesOut(
        window_hours=window_hours,
        since=since,
        totals=dict(totals),
        truncated=truncated,
        domains=domains,
    )
    return out, list(per_domain)


def _cooldowns(db: Session, domains: list[str], now: datetime) -> list[CooldownOut]:
    if not domains:
        return []
    rows = db.scalars(
        select(DomainRateLimit)
        .where(DomainRateLimit.domain.in_(domains), DomainRateLimit.next_allowed_at > now)
        .order_by(DomainRateLimit.next_allowed_at.desc())
    ).all()
    return [
        CooldownOut(
            domain=r.domain,
            next_allowed_at=r.next_allowed_at,
            seconds_remaining=round((r.next_allowed_at - now).total_seconds(), 1),
        )
        for r in rows
    ]


def get_status(
    db: Session,
    settings: Settings,
    owner_id: uuid.UUID,
    window_hours: int,
    reader: HealthReader = read_health_key,
    now: datetime | None = None,
) -> BrowserStatusOut:
    now = now or datetime.now(UTC)
    recent, user_domains = _recent(db, owner_id, window_hours, now)
    return BrowserStatusOut(
        generated_at=now,
        worker=worker_health(settings, reader, now),
        runs=_user_runs(db, owner_id),
        config=fetch_config(settings),
        cooldowns=_cooldowns(db, user_domains, now),
        recent=recent,
    )
