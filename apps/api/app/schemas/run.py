"""Execution API shapes. Never the raw checkpoint, lease or worker ids, or source page text."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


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


class ReportMessageOut(BaseModel):
    """One turn of a report's follow-up thread."""

    id: uuid.UUID
    run_id: uuid.UUID
    role: Literal["user", "assistant"]
    content_markdown: str
    cited_numbers: list[int]
    sources: list[CitedSourceOut]
    model_identifier: str | None
    created_at: datetime


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=2_000)

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Enter a question.")
        return value


class AskOut(BaseModel):
    question: ReportMessageOut
    answer: ReportMessageOut


class PreviousRunOut(BaseModel):
    id: uuid.UUID
    finished_at: datetime | None


class ChangeSourceOut(BaseModel):
    url: str
    title: str


class RunChangesOut(BaseModel):
    """What changed since the previous completed run. ``S<n>`` ids are sources of this run,
    ``P<n>`` ids sources of the previous run. ``summary_markdown`` is the optional AI summary
    (it passed the change guard); ``diff`` is PARE's own comparison."""

    run_id: uuid.UUID
    previous_run: PreviousRunOut
    counts: dict[str, int]
    diff: dict[str, Any]
    summary_markdown: str | None
    model_identifier: str | None
    sources: dict[str, ChangeSourceOut]
    previous_sources: dict[str, ChangeSourceOut]
