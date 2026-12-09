"""Database side of extraction and reports: which sources still need extracting, recording
extraction results with their verbatim checks, supported claims, the run's AI cost, the
Sources section and saving a guarded report. Writes happen under the run lease."""

import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.citation_guard import encode_parens
from app.domain.quote_check import ClaimCheck
from app.models import CapturedSource, ExtractedClaim, Report, SourceExtraction
from app.models.enums import ClaimStatus, ExtractionStatus, SourceStatus
from app.services.run_service import lock_owned_run


class ReportRejectedError(Exception):
    """The database refused the report (citation-guard trigger)."""


@dataclass(frozen=True)
class SourceForExtraction:
    id: uuid.UUID
    citation_number: int
    title: str | None
    url: str
    final_url: str | None
    text: str


@dataclass(frozen=True)
class CapturedRef:
    url: str
    final_url: str | None
    title: str | None


@dataclass(frozen=True)
class CallMeta:
    prompt_version: str
    call_id: uuid.UUID | None = None
    provider_name: str | None = None
    model_identifier: str | None = None
    est_cost_usd: Decimal | None = None


def sources_to_extract(db: Session, run_id: uuid.UUID) -> list[SourceForExtraction]:
    """Captured sources of the run without an extraction row yet, in citation order."""
    done = select(SourceExtraction.source_id).where(SourceExtraction.run_id == run_id)
    rows = db.scalars(
        select(CapturedSource)
        .where(
            CapturedSource.run_id == run_id,
            CapturedSource.status == SourceStatus.CAPTURED.value,
            CapturedSource.id.not_in(done),
        )
        .order_by(CapturedSource.citation_number)
    ).all()
    out = [
        SourceForExtraction(
            id=r.id,
            citation_number=r.citation_number or 0,
            title=r.title,
            url=r.url,
            final_url=r.final_url,
            text=r.extracted_text or "",
        )
        for r in rows
    ]
    db.rollback()
    return out


def record_extraction(
    db: Session,
    run_id: uuid.UUID,
    worker_id: str,
    source: SourceForExtraction,
    *,
    meta: CallMeta,
    claims: list[tuple[dict[str, str], ClaimCheck]] = (),  # type: ignore[assignment]
    error_code: str | None = None,
    truncated: bool = False,
) -> SourceExtraction | None:
    """Store one source's extraction and all its claims in one transaction. Commits.

    Returns None if the source was already recorded (a repeated attempt)."""
    now = datetime.now(UTC)
    run = lock_owned_run(db, run_id, worker_id, now)
    supported = sum(1 for _, check in claims if check.status is ClaimStatus.SUPPORTED)
    extraction = SourceExtraction(
        id=uuid.uuid4(),
        run_id=run.id,
        task_id=run.task_id,
        owner_id=run.owner_id,
        source_id=source.id,
        status=(ExtractionStatus.FAILED if error_code else ExtractionStatus.DONE).value,
        error_code=error_code,
        claim_count=len(claims),
        supported_count=supported,
        truncated=truncated,
        prompt_version=meta.prompt_version,
        call_id=meta.call_id,
        provider_name=meta.provider_name,
        model_identifier=meta.model_identifier,
        est_cost_usd=meta.est_cost_usd,
    )
    db.add(extraction)
    db.flush()  # the claims reference it; there is no ORM relationship to order the inserts
    for claim, check in claims:
        db.add(
            ExtractedClaim(
                run_id=run.id,
                task_id=run.task_id,
                owner_id=run.owner_id,
                extraction_id=extraction.id,
                source_id=source.id,
                citation_number=source.citation_number,
                entity_name=claim["entity_name"][:200],
                field_name=claim["field_name"][:80],
                value=claim["value"][:300],
                quote=claim["quote"][:600],
                status=check.status.value,
                reason=check.reason,
            )
        )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if "uq_source_extractions_run_source" in str(exc.orig):
            return None  # this source was already recorded (a repeated attempt)
        raise
    return extraction


def run_ai_cost(db: Session, run_id: uuid.UUID) -> Decimal:
    total = Decimal(0)
    for model in (SourceExtraction, Report):
        value = db.scalar(
            select(func.coalesce(func.sum(model.est_cost_usd), 0)).where(model.run_id == run_id)
        )
        total += Decimal(value or 0)
    db.rollback()
    return total


def supported_claims(db: Session, run_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(ExtractedClaim)
        .where(
            ExtractedClaim.run_id == run_id,
            ExtractedClaim.status == ClaimStatus.SUPPORTED.value,
        )
        .order_by(
            ExtractedClaim.entity_name, ExtractedClaim.field_name, ExtractedClaim.citation_number
        )
    ).all()
    out = [
        {
            "entity": r.entity_name,
            "field": r.field_name,
            "value": r.value,
            "quote": r.quote,
            "source": f"S{r.citation_number}",
        }
        for r in rows
    ]
    db.rollback()
    return out


def captured_map(db: Session, run_id: uuid.UUID) -> dict[int, CapturedRef]:
    rows = db.scalars(
        select(CapturedSource).where(
            CapturedSource.run_id == run_id,
            CapturedSource.status == SourceStatus.CAPTURED.value,
        )
    ).all()
    out = {
        r.citation_number: CapturedRef(r.url, r.final_url, r.title)
        for r in rows
        if r.citation_number is not None
    }
    db.rollback()
    return out


_URLISH = re.compile(
    r"(?i)\b(?:[a-z][a-z0-9+.\-]*://|www\.)\S*|\b(?:javascript|data|vbscript|file):\S*"
)
_UNSAFE_TITLE_CHARS = re.compile(r"[\[\]()<>`*_#|\\]")


def safe_title(title: str | None, fallback: str) -> str:
    """A page title is untrusted text: strip anything that could look like a link, a
    citation or Markdown structure before PARE writes it into the Sources section."""
    text = _URLISH.sub("", title or "")
    text = _UNSAFE_TITLE_CHARS.sub("", text)
    text = " ".join(text.split())[:200]
    return text or fallback


def sources_section(captured: dict[int, CapturedRef], numbers: list[int]) -> str:
    lines = ["## Sources", ""]
    for n in numbers:
        ref = captured.get(n)
        if ref is None:
            continue
        host = re.sub(r"^https?://", "", ref.url).split("/", 1)[0]
        lines.append(f"- [S{n}] [{safe_title(ref.title, host)}]({encode_parens(ref.url)})")
    if len(lines) == 2:
        lines.append("No sources were cited.")
    return "\n".join(lines)


def compose_report(title: str, body: str, sources: str) -> str:
    return f"# {title.strip()}\n\n{body.strip()}\n\n{sources}\n"


def existing_report(db: Session, run_id: uuid.UUID) -> Report | None:
    report = db.scalar(select(Report).where(Report.run_id == run_id))
    db.rollback()
    return report


def save_report(
    db: Session,
    run_id: uuid.UUID,
    worker_id: str,
    *,
    title: str,
    content: str,
    cited: list[int],
    meta: CallMeta,
) -> Report:
    """Insert the guarded report. The DB trigger re-checks citations and links. Commits."""
    run = lock_owned_run(db, run_id, worker_id, datetime.now(UTC))
    existing = db.scalar(select(Report).where(Report.run_id == run.id))
    if existing is not None:
        db.commit()
        return existing
    report = Report(
        run_id=run.id,
        task_id=run.task_id,
        owner_id=run.owner_id,
        title=title[:300],
        content_markdown=content,
        cited_numbers=cited,
        content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
        prompt_version=meta.prompt_version,
        call_id=meta.call_id,
        provider_name=meta.provider_name,
        model_identifier=meta.model_identifier,
        est_cost_usd=meta.est_cost_usd,
    )
    db.add(report)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ReportRejectedError(str(exc.orig).splitlines()[0][:200]) from exc
    return report


def claim_counts(db: Session, run_id: uuid.UUID) -> dict[str, int]:
    rows = db.execute(
        select(ExtractedClaim.status, func.count())
        .where(ExtractedClaim.run_id == run_id)
        .group_by(ExtractedClaim.status)
    ).all()
    failed = db.scalar(
        select(func.count()).where(
            SourceExtraction.run_id == run_id,
            SourceExtraction.status == ExtractionStatus.FAILED.value,
        )
    )
    db.rollback()
    counts = {status.value: 0 for status in ClaimStatus}
    counts.update({status: n for status, n in rows})
    counts["extraction_failed"] = failed or 0
    return counts
