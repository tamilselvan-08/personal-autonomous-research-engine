"""Execution API shapes. Never the raw checkpoint, lease or worker ids, or source page text."""

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel


class RunSummaryOut(BaseModel):
    id: uuid.UUID
    task_id: uuid.UUID
    status: str
    trigger: str
    plan_version: int
    attempt: int
    max_attempts: int
    current_step: str | None
    scheduled_for: datetime
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    error_code: str | None
    report_id: uuid.UUID | None


class ClaimCounts(BaseModel):
    supported: int = 0
    unsupported: int = 0
    extraction_failed: int = 0


class RunOut(RunSummaryOut):
    completed_steps: list[str]
    stop_reason: str | None
    checkpoint_at: datetime | None
    error_message: str | None
    sources: dict[str, int]
    claims: ClaimCounts


class SourceOut(BaseModel):
    id: uuid.UUID
    citation_id: str | None
    url: str
    final_url: str | None
    title: str | None
    status: str
    reason: str | None
    method: str
    http_status: int | None
    fetched_at: datetime
    content_hash: str | None
    text_chars: int | None
    search_query: str | None


class ClaimOut(BaseModel):
    id: uuid.UUID
    source_id: uuid.UUID
    citation_id: str
    entity_name: str
    field_name: str
    value: str
    quote: str
    status: str
    reason: str | None
    created_at: datetime


class CitedSourceOut(BaseModel):
    id: str
    url: str
    title: str | None


class ReportOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    task_id: uuid.UUID
    title: str
    content_markdown: str
    sources: list[CitedSourceOut]
    content_hash: str
    prompt_version: str
    provider_name: str | None
    model_identifier: str | None
    est_cost_usd: Decimal | None
    created_at: datetime
