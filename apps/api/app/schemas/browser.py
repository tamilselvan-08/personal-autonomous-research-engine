"""Browser Manager status: worker health, fetch settings, domain cooldowns and recent sources.

Scoped to the signed-in user: only domains that user's own runs fetched are listed, and
never a URL or page text.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class WorkerOut(BaseModel):
    status: Literal["online", "offline", "unknown"]
    last_seen_at: datetime | None = None
    # From the worker's health record (all users): jobs in progress, messages waiting.
    jobs_ongoing: int | None = None
    queued_jobs: int | None = None
    detail: str


class UserRunsOut(BaseModel):
    queued: int
    running: int


class FetchConfigOut(BaseModel):
    fetch_timeout_seconds: float
    fetch_max_bytes: int
    fetch_max_text_chars: int
    fetch_domain_interval_seconds: float
    fetch_allowed_ports: list[int]
    fetch_user_agent: str
    robots_cache_seconds: int
    search_results_per_query: int
    run_max_sources: int
    worker_max_jobs: int
    worker_job_timeout_seconds: int
    run_lease_seconds: int
    run_max_attempts: int
    run_cancel_check_seconds: float


class CooldownOut(BaseModel):
    domain: str
    next_allowed_at: datetime
    seconds_remaining: float


class DomainStatsOut(BaseModel):
    domain: str
    total: int
    captured: int
    blocked: int
    robots_disallowed: int
    unsafe_url: int
    skipped: int
    failed: int
    last_fetched_at: datetime


class RecentSourcesOut(BaseModel):
    window_hours: int
    since: datetime
    totals: dict[str, int]
    # True when the window held more rows than were read (newest rows are used).
    truncated: bool
    domains: list[DomainStatsOut]


class BrowserStatusOut(BaseModel):
    generated_at: datetime
    worker: WorkerOut
    runs: UserRunsOut
    config: FetchConfigOut
    cooldowns: list[CooldownOut]
    recent: RecentSourcesOut
