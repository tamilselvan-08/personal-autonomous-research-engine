"""Follow-up questions about a completed report (migration 0012).

The answer comes from the run's own material only: its report, its verified values and
excerpts of its captured pages, chosen by a simple deterministic keyword match against the
question. It passes the Citation Guard (one retry with the violations) before the question
and the answer are saved together. Nothing is saved when the answer is rejected or the AI call
fails. No database transaction stays open while the model answers.
"""

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.errors import ErrorClass
from app.ai.router import (
    AINotConfiguredError,
    AIProviderConfigError,
    AIRequestRejectedError,
    AIRoutingError,
)
from app.core.config import Settings
from app.core.errors import AppError, ConflictError
from app.domain.citation_guard import check_report, cited_numbers
from app.models import CapturedSource, Report, ReportMessage
from app.models.enums import ModelRole, RunStatus, SourceStatus
from app.models.report_message import ROLE_ASSISTANT, ROLE_USER
from app.schemas.run import CitedSourceOut, ReportMessageOut
from app.services import audit_service, report_service
from app.services.ai_service import AIService
from app.services.followup_prompt import FollowUpAnswer, build_followup_prompt
from app.services.run_query_service import get_owned_run

logger = logging.getLogger(__name__)

MAX_THREAD_MESSAGES = 100  # questions and answers together
LIST_LIMIT = 200
HISTORY_MESSAGES = 6
MAX_CLAIMS = 300
MAX_EXCERPT_SOURCES = 8
EXCERPT_CHARS = 3_000
EXCERPTS_TOTAL_CHARS = 24_000
FALLBACK_EXCERPT_CHARS = 1_000
MAX_ATTEMPTS = 2

_WORD = re.compile(r"[a-z0-9]{3,}")
_STOP = frozenset(
    [
        "the",
        "and",
        "for",
        "are",
        "was",
        "were",
        "what",
        "which",
        "who",
        "whom",
        "whose",
        "when",
        "where",
        "why",
        "how",
        "does",
        "did",
        "has",
        "have",
        "had",
        "with",
        "from",
        "this",
        "that",
        "these",
        "those",
        "their",
        "there",
        "they",
        "them",
        "its",
        "into",
        "about",
        "than",
        "then",
        "also",
        "can",
        "could",
        "would",
        "should",
        "will",
        "shall",
        "may",
        "might",
        "must",
        "not",
        "but",
        "any",
        "all",
        "each",
        "per",
        "our",
        "your",
        "you",
        "his",
        "her",
        "she",
        "him",
        "its",
        "more",
        "most",
        "less",
        "least",
        "many",
        "much",
        "some",
        "such",
        "only",
        "very",
        "just",
        "over",
        "under",
    ]
)


@dataclass(frozen=True)
class _Source:
    number: int
    url: str
    final_url: str | None
    title: str | None
    text: str


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP}


def _best_window(text: str, terms: set[str], size: int) -> tuple[int, str]:
    """The ``size``-character window of ``text`` around its best-matching paragraph."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n|(?<=[.!?])\s+(?=[A-Z])", text) if p.strip()]
    if not paragraphs:
        return 0, ""
    scores = [len(terms & _words(p)) for p in paragraphs]
    best = max(range(len(paragraphs)), key=lambda i: (scores[i], -i))
    lo = hi = best
    chosen = paragraphs[best]
    while True:
        grew = False
        if lo > 0 and len(chosen) + len(paragraphs[lo - 1]) + 1 <= size:
            lo -= 1
            chosen = paragraphs[lo] + " " + chosen
            grew = True
        if hi < len(paragraphs) - 1 and len(chosen) + len(paragraphs[hi + 1]) + 1 <= size:
            hi += 1
            chosen = chosen + " " + paragraphs[hi]
            grew = True
        if not grew:
            break
    window = " ".join(chosen.split())[:size]
    return len(terms & _words(window)), window


def select_excerpts(question: str, sources: list[_Source]) -> list[dict[str, Any]]:
    """Deterministic retrieval: the sources sharing the most words with the question, each
    with its best window, within a total budget. Without any match, the start of the first
    few sources is given so the model can say the answer isn't there."""
    terms = _words(question)
    scored = []
    for s in sources:
        score, window = _best_window(s.text, terms, EXCERPT_CHARS) if terms else (0, "")
        scored.append((score, s, window))
    hits = sorted((x for x in scored if x[0] > 0), key=lambda x: (-x[0], x[1].number))
    picked = [(s, w) for _, s, w in hits[:MAX_EXCERPT_SOURCES]]
    if not picked:
        picked = [
            (s, " ".join(s.text.split())[:FALLBACK_EXCERPT_CHARS])
            for s in sorted(sources, key=lambda s: s.number)[:4]
        ]
    out, used = [], 0
    for s, window in picked:
        if used >= EXCERPTS_TOTAL_CHARS:
            break
        text = window[: EXCERPTS_TOTAL_CHARS - used]
        used += len(text)
        out.append({"id": f"S{s.number}", "text": text})
    return out


def _message_out(m: ReportMessage, captured: dict[int, _Source]) -> ReportMessageOut:
    return ReportMessageOut(
        id=m.id,
        run_id=m.run_id,
        role=m.role,
        content_markdown=m.content_markdown,
        cited_numbers=list(m.cited_numbers or []),
        sources=[
            CitedSourceOut(
                id=f"S{n}", url=captured[n].final_url or captured[n].url, title=captured[n].title
            )
            for n in (m.cited_numbers or [])
            if n in captured
        ],
        model_identifier=m.model_identifier,
        created_at=m.created_at,
    )


def _captured(db: Session, run_id: uuid.UUID) -> dict[int, _Source]:
    rows = db.scalars(
        select(CapturedSource).where(
            CapturedSource.run_id == run_id,
            CapturedSource.status == SourceStatus.CAPTURED.value,
        )
    ).all()
    return {
        r.citation_number: _Source(
            r.citation_number, r.url, r.final_url, r.title, r.extracted_text or ""
        )
        for r in rows
        if r.citation_number is not None
    }


def list_messages(db: Session, owner_id: uuid.UUID, run_id: uuid.UUID) -> list[ReportMessageOut]:
    run = get_owned_run(db, owner_id, run_id)
    rows = db.scalars(
        select(ReportMessage)
        .where(ReportMessage.run_id == run.id)
        .order_by(ReportMessage.created_at, ReportMessage.id)
        .limit(LIST_LIMIT)
    ).all()
    captured = _captured(db, run.id) if rows else {}
    return [_message_out(m, captured) for m in rows]


def _map_ai_error(exc: AIRoutingError) -> AppError:
    details = {"error_class": exc.error_class.value if exc.error_class else None}
    if isinstance(exc, AINotConfiguredError):
        return AppError(
            "No model is configured to answer. In AI Providers, choose a primary model for the "
            "Summarizer role (or the Default chain).",
            code="ANSWER_MODEL_NOT_CONFIGURED",
            status_code=409,
            details=details,
        )
    if isinstance(exc, AIProviderConfigError):
        return AppError(
            f"The answering model could not be used: {exc.message}",
            code="ANSWER_PROVIDER_ERROR",
            status_code=409,
            details=details,
        )
    if isinstance(exc, AIRequestRejectedError):
        return AppError(
            f"The answering model rejected the request: {exc.message}",
            code="ANSWER_REQUEST_REJECTED",
            status_code=422,
            details=details,
        )
    if exc.error_class is ErrorClass.TIMEOUT:
        return AppError(
            "The model did not answer in time. Try again.",
            code="ANSWER_TIMEOUT",
            status_code=504,
            details=details,
        )
    if exc.error_class is ErrorClass.INVALID_RESPONSE:
        return AppError(
            "The model's reply could not be read, even after a repair attempt. Try again.",
            code="ANSWER_INVALID_OUTPUT",
            status_code=502,
            details=details,
        )
    return AppError(
        "No answering model is available right now. Check AI Providers and try again.",
        code="ANSWER_MODEL_UNAVAILABLE",
        status_code=503,
        details=details,
    )


def ask(
    db: Session,
    ai: AIService,
    settings: Settings,
    owner_id: uuid.UUID,
    run_id: uuid.UUID,
    question: str,
) -> tuple[ReportMessageOut, ReportMessageOut]:
    question = question.strip()
    run = get_owned_run(db, owner_id, run_id)
    report = db.scalar(select(Report).where(Report.run_id == run.id))
    if run.status != RunStatus.COMPLETED.value or report is None:
        raise ConflictError(
            "Follow-up questions need a completed run with a report.", code="REPORT_NOT_READY"
        )
    count = (
        db.scalar(
            select(func.count()).select_from(ReportMessage).where(ReportMessage.run_id == run.id)
        )
        or 0
    )
    if count + 2 > MAX_THREAD_MESSAGES:
        raise ConflictError(
            f"This report's conversation is full ({MAX_THREAD_MESSAGES} messages). "
            "Start a new run to ask more.",
            code="THREAD_FULL",
        )
    history_rows = db.scalars(
        select(ReportMessage)
        .where(ReportMessage.run_id == run.id)
        .order_by(ReportMessage.created_at.desc(), ReportMessage.id.desc())
        .limit(HISTORY_MESSAGES)
    ).all()
    history = [{"role": m.role, "content": m.content_markdown} for m in reversed(history_rows)]
    report_markdown = report.content_markdown
    task_id = run.task_id
    captured = _captured(db, run.id)
    claims = report_service.supported_claims(db, run.id)[:MAX_CLAIMS]  # ends the transaction
    db.rollback()

    sources = [
        {"id": f"S{n}", "title": report_service.safe_title(s.title, s.url)}
        for n, s in sorted(captured.items())
    ]
    excerpts = select_excerpts(question, list(captured.values()))
    guard_map = {n: (s.url, s.final_url) for n, s in captured.items()}

    violations: list[dict[str, str]] = []
    answer: FollowUpAnswer | None = None
    result = None
    prompt_version = ""
    for _ in range(MAX_ATTEMPTS):
        prompt = build_followup_prompt(
            question=question,
            history=history,
            report_markdown=report_markdown,
            claims=claims,
            sources=sources,
            excerpts=excerpts,
            violations=violations or None,
        )
        prompt_version = prompt.prompt_version
        try:
            result = ai.complete_structured(
                owner_id=owner_id,
                schema=FollowUpAnswer,
                messages=prompt.messages,
                role=ModelRole.SUMMARIZER,
                max_output_tokens=1_500,
                temperature=0.2,
                timeout_seconds=settings.ai_step_timeout_seconds,
            )
        except AIRoutingError as exc:
            raise _map_ai_error(exc) from None
        draft: FollowUpAnswer = result.data
        text = draft.answer.strip()
        found = check_report(text, "", guard_map, require_citation=draft.answerable)
        if not found:
            answer = FollowUpAnswer(answer=text, answerable=draft.answerable)
            break
        violations = [{"code": v.code, "detail": v.detail} for v in found]
        logger.info("follow-up answer rejected by citation guard: %s", violations)
    if answer is None or result is None:
        raise AppError(
            "The answer didn't pass PARE's citation check, even after a retry, so it wasn't "
            "shown or saved. Try asking in a different way.",
            code="ANSWER_REJECTED",
            status_code=422,
            details={"violations": violations},
        )

    numbers = [n for n in dict.fromkeys(cited_numbers(answer.answer)) if n in captured]
    asked_at = datetime.now(UTC)
    q = ReportMessage(
        run_id=run_id,
        owner_id=owner_id,
        role=ROLE_USER,
        content_markdown=question,
        cited_numbers=[],
        created_at=asked_at,
    )
    a = ReportMessage(
        run_id=run_id,
        owner_id=owner_id,
        role=ROLE_ASSISTANT,
        content_markdown=answer.answer,
        cited_numbers=numbers,
        prompt_version=prompt_version,
        call_id=result.call_id,
        provider_name=result.provider_name,
        model_identifier=result.model_identifier,
        created_at=asked_at + timedelta(microseconds=1),
    )
    db.add_all([q, a])
    audit_service.record(
        db,
        actor_id=owner_id,
        action="report.followup",
        entity_type="task_run",
        entity_id=run_id,
        data={"task_id": str(task_id), "answerable": answer.answerable, "cited": numbers},
    )
    db.commit()
    return _message_out(q, captured), _message_out(a, captured)
