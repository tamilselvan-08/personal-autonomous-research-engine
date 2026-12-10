"""Export a run's guarded report as PDF, Word, CSV, Markdown or JSON.

Owner only: other users get 404, like every run route. A run without a report gets
``404 REPORT_NOT_READY``. The Markdown export is the stored report, byte for byte; PDF and
Word are rendered from it; CSV and JSON add the verified claims behind it. Exports are
short CPU work on one bounded report, so they run in the request, not in a worker.
"""

import re
import unicodedata
import uuid
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.export.pdf import render_pdf
from app.export.tabular import render_csv, render_json
from app.export.word import render_docx
from app.models import CapturedSource, ExtractedClaim
from app.models.enums import ClaimStatus
from app.services import run_query_service

MAX_EXPORT_CLAIMS = 5000
EXPORT_FORMAT_VERSION = 1


class ExportFormat(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    CSV = "csv"
    MD = "md"
    JSON = "json"


MEDIA_TYPES = {
    ExportFormat.PDF: "application/pdf",
    ExportFormat.DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ExportFormat.CSV: "text/csv; charset=utf-8",
    ExportFormat.MD: "text/markdown; charset=utf-8",
    ExportFormat.JSON: "application/json",
}


@dataclass(frozen=True)
class ExportFile:
    content: bytes
    media_type: str
    filename: str  # ASCII only, safe in a header
    filename_utf8: str  # RFC 5987 encoded

    def content_disposition(self) -> str:
        return f"attachment; filename=\"{self.filename}\"; filename*=UTF-8''{self.filename_utf8}"


def _slug(text: str, *, ascii_only: bool) -> str:
    text = unicodedata.normalize("NFKC", text)
    if ascii_only:
        text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^\w]+", "-", text.lower(), flags=re.ASCII if ascii_only else 0)
    text = re.sub(r"[-_]{2,}", "-", text).strip("-_")
    return text[:60].strip("-_")


def filenames(title: str, date: str, ext: str) -> tuple[str, str]:
    """(ascii filename, RFC 5987 encoded UTF-8 filename) from an untrusted title."""
    ascii_slug = _slug(title, ascii_only=True) or "report"
    unicode_slug = _slug(title, ascii_only=False) or ascii_slug
    ascii_name = f"pare-report-{ascii_slug}-{date}.{ext}"
    utf8_name = quote(f"pare-report-{unicode_slug}-{date}.{ext}", safe="")
    return ascii_name, utf8_name


def _claims(db: Session, run_id: uuid.UUID) -> list[dict[str, object]]:
    rows = db.execute(
        select(ExtractedClaim, CapturedSource.url, CapturedSource.title)
        .join(CapturedSource, CapturedSource.id == ExtractedClaim.source_id)
        .where(
            ExtractedClaim.run_id == run_id,
            ExtractedClaim.status == ClaimStatus.SUPPORTED.value,
        )
        .order_by(
            ExtractedClaim.entity_name, ExtractedClaim.field_name, ExtractedClaim.citation_number
        )
        .limit(MAX_EXPORT_CLAIMS)
    ).all()
    return [
        {
            "entity": claim.entity_name,
            "field": claim.field_name,
            "value": claim.value,
            "citation": f"S{claim.citation_number}",
            "source_url": url,
            "source_title": title,
            "quote": claim.quote,
        }
        for claim, url, title in rows
    ]


def export_report(
    db: Session,
    settings: Settings,
    owner_id: uuid.UUID,
    run_id: uuid.UUID,
    fmt: ExportFormat,
) -> ExportFile:
    report = run_query_service.get_report(db, owner_id, run_id)  # 404 / REPORT_NOT_READY
    date = report.created_at.strftime("%Y-%m-%d")
    if fmt is ExportFormat.MD:
        content = report.content_markdown.encode("utf-8")
    elif fmt is ExportFormat.PDF:
        content = render_pdf(
            report.content_markdown,
            title=report.title,
            created_at=report.created_at,
            font_path=settings.pdf_font_path,
        )
    elif fmt is ExportFormat.DOCX:
        content = render_docx(
            report.content_markdown, title=report.title, created_at=report.created_at
        )
    elif fmt is ExportFormat.CSV:
        content = render_csv(_claims(db, run_id))
    else:
        content = render_json(
            {
                "format": "pare-report",
                "format_version": EXPORT_FORMAT_VERSION,
                "report": {
                    "id": str(report.id),
                    "run_id": str(report.run_id),
                    "task_id": str(report.task_id),
                    "title": report.title,
                    "created_at": report.created_at.isoformat(),
                    "content_hash": report.content_hash,
                    "prompt_version": report.prompt_version,
                    "provider_name": report.provider_name,
                    "model_identifier": report.model_identifier,
                },
                "content_markdown": report.content_markdown,
                "sources": [s.model_dump() for s in report.sources],
                "claims": _claims(db, run_id),
            }
        )
    db.rollback()
    ascii_name, utf8_name = filenames(report.title, date, fmt.value)
    return ExportFile(content, MEDIA_TYPES[fmt], ascii_name, utf8_name)
