"""Per-domain politeness limit shared by every worker, kept in PostgreSQL.

One row per registrable domain (eTLD+1) holds the earliest time the next request may be
sent. ``acquire`` reserves the next slot under a row lock and returns how long the caller
must wait, so concurrent workers line up instead of hitting a site together.
"""

from datetime import UTC, datetime, timedelta
from functools import lru_cache
from urllib.parse import urlsplit

import tldextract
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import DomainRateLimit


@lru_cache(maxsize=1)
def _extractor() -> tldextract.TLDExtract:
    # Bundled public-suffix snapshot only: never downloads the list at runtime.
    return tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)


def domain_key(url: str) -> str:
    """Registrable domain of the URL's host (``a.b.example.co.uk`` -> ``example.co.uk``);
    the host itself for IP literals and hosts without a public suffix."""
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    parts = _extractor()(host)
    return parts.top_domain_under_public_suffix or host


def acquire(
    db: Session, domain: str, interval_seconds: float, now: datetime | None = None
) -> float:
    """Reserve the next request slot for ``domain``. Returns seconds to wait. Commits."""
    now = now or datetime.now(UTC)
    db.execute(
        insert(DomainRateLimit)
        .values(domain=domain, next_allowed_at=now)
        .on_conflict_do_nothing(index_elements=["domain"])
    )
    row = db.scalars(
        select(DomainRateLimit).where(DomainRateLimit.domain == domain).with_for_update()
    ).one()
    start = max(now, row.next_allowed_at)
    row.next_allowed_at = start + timedelta(seconds=interval_seconds)
    row.updated_at = now
    db.commit()
    return max(0.0, (start - now).total_seconds())
