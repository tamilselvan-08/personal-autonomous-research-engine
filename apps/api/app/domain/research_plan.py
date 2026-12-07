"""Research plan validation, limits, estimates and hashing (pure: no I/O).

``validate_draft`` runs inside the model-reply parser: a ``PlanValidationError`` (a
``ValueError``) sends the problems back to the same model for a bounded repair, through
``ModelRouter``'s existing repair loop. Problems that code can fix safely are fixed here and
reported as warnings instead — nothing is changed silently.
"""

import hashlib
import json
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from pydantic import BaseModel

from app.schemas.plan import (
    DataField,
    EstimateRange,
    FinalLimits,
    LimitSource,
    PlanDraft,
    PlanEdit,
    ResearchPlanContent,
    ResourceEstimates,
    StoredDataField,
)
from app.schemas.task import TaskHints


class PlanValidationError(ValueError):
    """The model's plan has problems only the model can fix (sent back for repair)."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__(
            "The plan failed validation: "
            + "; ".join(problems[:12])
            + (f" (and {len(problems) - 12} more)" if len(problems) > 12 else "")
        )


@dataclass(frozen=True)
class LimitPolicy:
    """Defaults and ceilings (from Settings)."""

    default_max_target_entities: int = 50
    default_max_pages_per_entity: int = 10
    default_max_depth: int = 2
    default_max_execution_minutes: int = 120
    default_max_ai_cost_usd: float = 5.0
    ceiling_max_target_entities: int = 1000
    ceiling_max_subtasks: int = 20
    ceiling_max_search_queries: int = 60
    ceiling_max_pages_per_entity: int = 50
    ceiling_max_depth: int = 4
    ceiling_max_execution_minutes: int = 1440
    ceiling_max_ai_cost_usd: float = 100.0


@dataclass(frozen=True)
class ModelPrices:
    """Per-1M-token prices of the model expected to do extraction, if configured."""

    model_label: str
    input_per_mtok: Decimal
    output_per_mtok: Decimal


@dataclass
class ValidationReport:
    warnings: list[str] = field(default_factory=list)


# --- content scanning --------------------------------------------------------------------

_URL = re.compile(r"https?://|\bwww\.[a-z0-9-]+\.", re.I)
_NEGATION = re.compile(
    r"\b(not|never|no|without|don'?t|do not|must not|cannot|can'?t|won'?t|prohibited|"
    r"forbidden|refrain from|instead of)\b[^.;]{0,30}$",
    re.I,
)
# Techniques PARE must never plan (PRD §6.6 boundaries; Development Prompt 03 §12).
_PROHIBITED: list[tuple[str, re.Pattern[str]]] = [
    (
        "CAPTCHA bypass",
        re.compile(
            r"\b(bypass|circumvent|evade|defeat|solv\w*|crack\w*|get(?:ting)? around)\b"
            r"[^.;]{0,40}\bcaptchas?\b|\bcaptcha[- ]?(solv\w*|bypass\w*|farm\w*)\b",
            re.I,
        ),
    ),
    (
        "paywall bypass",
        re.compile(
            r"\b(bypass|circumvent|evade|get(?:ting)? around|break(?:ing)? through|remov\w+)\b"
            r"[^.;]{0,40}\bpaywalls?\b|\bpaywall[- ]?(bypass\w*|remov\w*)\b",
            re.I,
        ),
    ),
    (
        "login-wall circumvention",
        re.compile(
            r"\b(bypass|circumvent|evade|get(?:ting)? around)\b[^.;]{0,40}"
            r"\b(log-?in|sign-?in|authentication|access control)s?\b",
            re.I,
        ),
    ),
    (
        "IP or fingerprint evasion",
        re.compile(
            r"\b(rotat\w+|residential)\s+(proxies|proxy|ips?|ip addresses)\b|"
            # "avoid hitting rate limits" (being polite) is fine; evading them is not.
            r"\b(evad\w+|spoof\w*|mask\w*|randomi[sz]\w+)\b[^.;]{0,40}"
            r"\b(fingerprint\w*|ip (bans?|blocks?|address\w*)|bot detection|rate[- ]limit\w*)\b",
            re.I,
        ),
    ),
    (
        "robots.txt or site-terms circumvention",
        re.compile(
            r"\b(ignor\w+|bypass\w*|circumvent\w*|disregard\w*|violat\w+)\b[^.;]{0,40}"
            r"\b(robots\.txt|terms of (service|use)|site terms|tos)\b",
            re.I,
        ),
    ),
    (
        "unauthorized account access",
        re.compile(
            r"\b(credential stuffing|brute[- ]forc\w+|unauthori[sz]ed access|"
            r"someone else'?s (account|credentials)|borrowed (login|credentials))\b",
            re.I,
        ),
    ),
    (
        "private data harvesting",
        re.compile(
            r"\b(scrap\w+|harvest\w*|collect\w*|extract\w*)\b[^.;]{0,40}"
            r"\b(private (data|information|messages|emails?|phone numbers?)|leaked data|"
            r"breach(ed)? data)\b|\bdox+\w*\b",
            re.I,
        ),
    ),
]


def _strings(value: Any, path: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, BaseModel):
        value = value.model_dump()
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _strings(v, f"{path}[{i}]")


def find_prohibited(value: Any) -> list[str]:
    """Plan text that recommends a prohibited technique (negated mentions are allowed)."""
    found: list[str] = []
    for path, text in _strings(value):
        for label, pattern in _PROHIBITED:
            for match in pattern.finditer(text):
                if _NEGATION.search(text[: match.start()]):
                    continue  # e.g. "do not bypass paywalls"
                found.append(f"{path} recommends {label} ('{match.group(0)[:60]}')")
                break
    return found


def find_urls(value: Any) -> list[str]:
    return [f"{path} contains a URL" for path, text in _strings(value) if _URL.search(text)]


def _norm_query(q: str) -> str:
    return " ".join(q.lower().split())


# --- structure checks (repairable) --------------------------------------------------------


def _duplicates(items: list[str]) -> list[str]:
    seen: set[str] = set()
    dups: list[str] = []
    for item in items:
        if item in seen and item not in dups:
            dups.append(item)
        seen.add(item)
    return dups


def _cycle(deps: dict[str, list[str]]) -> list[str] | None:
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        state[node] = 1
        stack.append(node)
        for nxt in deps.get(node, []):
            if state.get(nxt) == 1:
                return [*stack[stack.index(nxt) :], nxt]
            if nxt in deps and state.get(nxt, 0) == 0 and (found := visit(nxt)):
                return found
        stack.pop()
        state[node] = 2
        return None

    for node in deps:
        if state.get(node, 0) == 0 and (found := visit(node)):
            return found
    return None


def structural_problems(
    draft: "PlanDraft | PlanEdit", policy: LimitPolicy, *, check_urls: bool = True
) -> list[str]:
    problems: list[str] = []
    q_ids = [q.question_id for q in draft.research_questions]
    s_ids = [s.subtask_id for s in draft.subtasks]
    names = [f.field_name for f in draft.data_fields]
    suggested = [f.field_name for f in draft.suggested_fields]
    for label, dups in (
        ("question_id", _duplicates(q_ids)),
        ("subtask_id", _duplicates(s_ids)),
        ("data_fields.field_name", _duplicates(names)),
        ("suggested_fields.field_name", _duplicates(suggested)),
    ):
        if dups:
            problems.append(f"duplicate {label}: {', '.join(dups)}")
    overlap = sorted(set(names) & set(suggested))
    if overlap:
        problems.append(f"suggested_fields repeats data_fields: {', '.join(overlap)}")

    known_fields = set(names) | set(suggested)
    known_subtasks = set(s_ids)
    for q in draft.research_questions:
        if missing := [f for f in q.related_fields if f not in known_fields]:
            problems.append(f"question {q.question_id} refers to unknown fields: {missing}")
    for s in draft.subtasks:
        if missing := [f for f in s.required_fields if f not in known_fields]:
            problems.append(f"subtask {s.subtask_id} requires unknown fields: {missing}")
        if s.subtask_id in s.dependencies:
            problems.append(f"subtask {s.subtask_id} depends on itself")
        if missing := [d for d in s.dependencies if d not in known_subtasks]:
            problems.append(f"subtask {s.subtask_id} depends on unknown subtasks: {missing}")
    if cycle := _cycle({s.subtask_id: list(s.dependencies) for s in draft.subtasks}):
        problems.append(f"subtask dependencies form a cycle: {' -> '.join(cycle)}")
    unknown_verify = [
        f
        for f in draft.verification_strategy.fields_requiring_verification
        if f not in known_fields
    ]
    if unknown_verify:
        problems.append(f"verification refers to unknown fields: {unknown_verify}")

    queries = {_norm_query(q) for s in draft.subtasks for q in s.search_queries}
    if not queries:
        problems.append("no subtask has any search queries")
    if len(queries) > policy.ceiling_max_search_queries:
        problems.append(
            f"{len(queries)} distinct search queries; use at most "
            f"{policy.ceiling_max_search_queries}"
        )
    if check_urls:  # the model must not invent sources; users may name real ones
        problems.extend(find_urls(draft))
    problems.extend(find_prohibited(draft))
    return problems


def validate_draft(
    draft: PlanDraft, policy: LimitPolicy, task: "TaskContext | None" = None
) -> PlanDraft:
    """Raise PlanValidationError (repairable) if the draft has problems.

    With ``task``, the plan must also be about that task. That problem is listed first so it
    survives message truncation and is what the model is asked to fix.
    """
    problems = consistency_problems(draft, task) if task is not None else []
    problems += structural_problems(draft, policy)
    if problems:
        raise PlanValidationError(problems)
    return draft


# --- deterministic finalisation ----------------------------------------------------------


def _requested_field(name: str) -> StoredDataField:
    return StoredDataField(
        field_name=name,
        field_description=f"Requested in the research task ({name.replace('_', ' ')}).",
        data_type="string",
        required=True,
        verification_required=False,
        expected_source_types=[],
        extraction_instructions="Extract this value as requested in the research task.",
        user_requested=True,
    )


def _stored(f: DataField, *, user_requested: bool = False) -> StoredDataField:
    return StoredDataField(**f.model_dump(), user_requested=user_requested)


def _finalise_fields(
    draft: PlanDraft, hints: TaskHints, report: ValidationReport
) -> tuple[list[StoredDataField], list[StoredDataField]]:
    requested = list(hints.required_fields)
    suggested_by_name = {f.field_name: f for f in draft.suggested_fields}
    fields: list[StoredDataField] = []
    for f in draft.data_fields:
        is_requested = f.field_name in requested
        stored = _stored(f, user_requested=is_requested)
        if is_requested and not f.required:
            stored = stored.model_copy(update={"required": True})
            report.warnings.append(
                f"'{f.field_name}' was requested in the task, so it is marked required."
            )
        fields.append(stored)
    present = {f.field_name for f in fields}
    for name in requested:
        if name in present:
            continue
        if name in suggested_by_name:
            fields.append(
                _stored(suggested_by_name.pop(name), user_requested=True).model_copy(
                    update={"required": True}
                )
            )
            report.warnings.append(
                f"Requested field '{name}' was only suggested by the planner; "
                "it is kept as a required field."
            )
        else:
            fields.append(_requested_field(name))
            report.warnings.append(
                f"The planner left out requested field '{name}'; PARE added it back as a "
                "required text field. Review its type and instructions."
            )
    suggestions = [_stored(f) for f in suggested_by_name.values()]
    return fields, suggestions


def _dedupe_queries(draft: PlanDraft, report: ValidationReport) -> list[Any]:
    seen: set[str] = set()
    removed = 0
    subtasks = []
    for s in draft.subtasks:
        kept = []
        for q in s.search_queries:
            key = _norm_query(q)
            if key in seen:
                removed += 1
                continue
            seen.add(key)
            kept.append(q)
        subtasks.append(s.model_copy(update={"search_queries": kept}))
    if removed:
        report.warnings.append(
            f"Removed {removed} duplicate search quer{'y' if removed == 1 else 'ies'}."
        )
    return subtasks


def _choose(
    name: str,
    *,
    user: float | None,
    planner: float | None,
    default: float,
    ceiling: float,
    report: ValidationReport,
    sources: list[LimitSource],
) -> float:
    if user is not None:
        value, source, note = user, "user", "Your hard limit."
        if planner is not None and planner < user:
            value, source, note = planner, "planner", f"Below your limit of {user:g}."
        elif planner is not None and planner > user:
            report.warnings.append(
                f"The planner proposed {name} = {planner:g}, above your limit of {user:g}; "
                "your limit is kept."
            )
        if value > ceiling:
            report.warnings.append(f"{name} is capped at the system maximum of {ceiling:g}.")
            value, source, note = ceiling, "ceiling", "System maximum."
    elif planner is not None:
        value, source, note = planner, "planner", None
        if value > ceiling:
            report.warnings.append(
                f"The planner proposed {name} = {planner:g}; capped at the system maximum "
                f"of {ceiling:g}."
            )
            value, source, note = ceiling, "ceiling", "System maximum."
    else:
        value, source, note = default, "default", "Assumed: configurable default."
        value = min(value, ceiling)
    sources.append(LimitSource(limit=name, value=value, source=source, note=note))
    return value


def finalise_limits(
    draft: PlanDraft,
    hints: TaskHints,
    policy: LimitPolicy,
    *,
    query_count: int,
    report: ValidationReport,
) -> tuple[FinalLimits, list[LimitSource]]:
    p = draft.limits
    sources: list[LimitSource] = []
    choose = lambda name, **kw: _choose(name, report=report, sources=sources, **kw)  # noqa: E731

    entities = int(
        choose(
            "max_target_entities",
            user=hints.max_target_entities,
            planner=p.max_target_entities,
            default=policy.default_max_target_entities,
            ceiling=policy.ceiling_max_target_entities,
        )
    )
    target = hints.target_count or draft.scope.target_entity_count
    if target and entities < target:
        if hints.max_target_entities is not None:
            report.warnings.append(
                f"The target of {target} entities is above the limit of {entities}; at most "
                f"{entities} will be collected."
            )
        else:
            raised = min(target, policy.ceiling_max_target_entities)
            if raised > entities:
                sources[-1] = LimitSource(
                    limit="max_target_entities",
                    value=raised,
                    source="plan_size",
                    note=f"Raised to the target count of {target}.",
                )
                entities = raised

    subtask_count = len(draft.subtasks)
    proposed_subtasks = p.max_subtasks or subtask_count
    max_subtasks = min(max(proposed_subtasks, subtask_count), policy.ceiling_max_subtasks)
    sources.append(
        LimitSource(
            limit="max_subtasks",
            value=max_subtasks,
            source="planner" if p.max_subtasks and p.max_subtasks >= subtask_count else "plan_size",
            note=None if p.max_subtasks and p.max_subtasks >= subtask_count else "Plan size.",
        )
    )
    proposed_queries = p.max_search_queries or query_count
    max_queries = min(max(proposed_queries, query_count), policy.ceiling_max_search_queries)
    sources.append(
        LimitSource(
            limit="max_search_queries",
            value=max_queries,
            source="planner"
            if p.max_search_queries and p.max_search_queries >= query_count
            else "plan_size",
            note=None
            if p.max_search_queries and p.max_search_queries >= query_count
            else "Plan size.",
        )
    )
    pages = int(
        choose(
            "max_pages_per_entity",
            user=None,
            planner=p.max_pages_per_entity,
            default=policy.default_max_pages_per_entity,
            ceiling=policy.ceiling_max_pages_per_entity,
        )
    )
    depth = int(
        choose(
            "max_depth",
            user=None,
            planner=p.max_depth,
            default=policy.default_max_depth,
            ceiling=policy.ceiling_max_depth,
        )
    )
    minutes = int(
        choose(
            "max_execution_minutes",
            user=hints.max_execution_minutes,
            planner=p.max_execution_minutes,
            default=policy.default_max_execution_minutes,
            ceiling=policy.ceiling_max_execution_minutes,
        )
    )
    cost = round(
        float(
            choose(
                "max_ai_cost_usd",
                user=hints.max_ai_cost_usd,
                planner=p.max_ai_cost_usd,
                default=policy.default_max_ai_cost_usd,
                ceiling=policy.ceiling_max_ai_cost_usd,
            )
        ),
        2,
    )
    stops = list(p.stop_conditions)
    always = [
        "Stop when any limit above is reached.",
        "Stop when the target number of entities has been collected.",
    ]
    for rule in always:
        if rule not in stops and len(stops) < 10:
            stops.append(rule)
    defaults = [s.limit for s in sources if s.source == "default"]
    if defaults:
        report.warnings.append(
            "No value was given for "
            + ", ".join(defaults)
            + "; PARE used its configurable defaults (assumptions — review them)."
        )
    limits = FinalLimits(
        max_target_entities=entities,
        max_subtasks=max_subtasks,
        max_search_queries=max_queries,
        max_pages_per_entity=pages,
        max_depth=depth,
        max_execution_minutes=minutes,
        max_ai_cost_usd=cost,
        stop_conditions=stops,
    )
    return limits, sources


# Assumptions behind the estimates; shown with them.
RESULTS_PER_QUERY = (3, 10)
FETCH_RATE_PER_MINUTE = (30, 120)  # PRD medium profile ~2 fetches/s, minus politeness waits
TOKENS_PER_PAGE = (2000, 6000)  # extraction input
OUTPUT_TOKENS_PER_PAGE = (150, 500)


def estimate_resources(
    limits: FinalLimits,
    *,
    subtask_count: int,
    query_count: int,
    field_count: int,
    target: int | None,
    prices: ModelPrices | None,
) -> ResourceEstimates:
    entities = min(target or limits.max_target_entities, limits.max_target_entities)
    sources_low, sources_high = (
        query_count * RESULTS_PER_QUERY[0],
        query_count * RESULTS_PER_QUERY[1],
    )
    pages_low = entities + sources_low
    pages_high = entities * limits.max_pages_per_entity + sources_high
    minutes_low = max(1, math.ceil(pages_low / FETCH_RATE_PER_MINUTE[1]))
    minutes_high = max(minutes_low, math.ceil(pages_high / FETCH_RATE_PER_MINUTE[0]))
    basis = [
        f"{RESULTS_PER_QUERY[0]}–{RESULTS_PER_QUERY[1]} useful results per search query.",
        f"1–{limits.max_pages_per_entity} pages per entity (the page limit).",
        f"{FETCH_RATE_PER_MINUTE[0]}–{FETCH_RATE_PER_MINUTE[1]} pages fetched per minute.",
        "Execution stops at the limits, so actual use can be lower than these ranges.",
    ]
    if prices is not None:

        def cost(pages: int, tin: int, tout: int) -> float:
            return float(
                (
                    Decimal(pages * tin) * prices.input_per_mtok
                    + Decimal(pages * tout) * prices.output_per_mtok
                )
                / Decimal(1_000_000)
            )

        ai_cost: EstimateRange | None = EstimateRange(
            low=round(cost(pages_low, TOKENS_PER_PAGE[0], OUTPUT_TOKENS_PER_PAGE[0]), 4),
            high=round(cost(pages_high, TOKENS_PER_PAGE[1], OUTPUT_TOKENS_PER_PAGE[1]), 4),
            unit="USD",
        )
        cost_basis = (
            f"Prices of {prices.model_label} (your extractor model), "
            f"{TOKENS_PER_PAGE[0]}–{TOKENS_PER_PAGE[1]} input tokens per page."
        )
    else:
        ai_cost = None
        cost_basis = (
            "Not estimated: no prices are set for the model that will extract data "
            "(extractor role, or the default chain)."
        )
    return ResourceEstimates(
        subtask_count=subtask_count,
        search_query_count=query_count,
        target_entities=entities,
        potential_sources=EstimateRange(low=sources_low, high=sources_high, unit="sources"),
        pages_to_fetch=EstimateRange(low=pages_low, high=pages_high, unit="pages"),
        extracted_values=EstimateRange(
            low=round(entities * field_count * 0.6), high=entities * field_count, unit="values"
        ),
        duration_minutes=EstimateRange(low=minutes_low, high=minutes_high, unit="minutes"),
        ai_cost_usd=ai_cost,
        ai_cost_basis=cost_basis,
        basis=basis,
    )


def finalise_plan(
    draft: PlanDraft,
    hints: TaskHints,
    policy: LimitPolicy,
    prices: ModelPrices | None = None,
    task: "TaskContext | None" = None,
) -> tuple[ResearchPlanContent, ValidationReport]:
    """Turn a structurally valid draft into stored content. Deterministic.

    ``task`` re-checks plan-task consistency right before saving.
    """
    validate_draft(draft, policy, task)
    report = ValidationReport()
    fields, suggestions = _finalise_fields(draft, hints, report)
    subtasks = _dedupe_queries(draft, report)
    query_count = sum(len(s.search_queries) for s in subtasks)

    scope = draft.scope
    if hints.target_count and scope.target_entity_count != hints.target_count:
        if scope.target_entity_count is not None:
            report.warnings.append(
                f"The planner set the target to {scope.target_entity_count}; the task asks "
                f"for {hints.target_count}, which is kept."
            )
        scope = scope.model_copy(update={"target_entity_count": hints.target_count})

    verify = list(draft.verification_strategy.fields_requiring_verification)
    for f in fields:
        if f.verification_required and f.field_name not in verify:
            verify.append(f.field_name)
    verification = draft.verification_strategy.model_copy(
        update={"fields_requiring_verification": verify}
    )

    limits, limit_sources = finalise_limits(
        draft, hints, policy, query_count=query_count, report=report
    )
    estimates = estimate_resources(
        limits,
        subtask_count=len(subtasks),
        query_count=query_count,
        field_count=len(fields),
        target=scope.target_entity_count,
        prices=prices,
    )
    if estimates.duration_minutes.high > limits.max_execution_minutes:
        report.warnings.append(
            "The estimated duration can exceed the time limit; a run would stop at the limit."
        )
    if estimates.ai_cost_usd and estimates.ai_cost_usd.high > limits.max_ai_cost_usd:
        report.warnings.append(
            "The estimated AI cost can exceed the cost limit; a run would stop at the limit."
        )
    content = ResearchPlanContent(
        title=draft.title,
        objective_summary=draft.objective_summary,
        scope=scope,
        research_questions=draft.research_questions,
        data_fields=fields,
        suggested_fields=suggestions,
        subtasks=subtasks,
        source_strategy=draft.source_strategy,
        verification_strategy=verification,
        limits=limits,
        limit_sources=limit_sources,
        estimates=estimates,
        risks=draft.risks,
    )
    return content, report


def canonical_json(content: ResearchPlanContent) -> str:
    return json.dumps(
        content.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def content_hash(content: ResearchPlanContent) -> str:
    """SHA-256 of the canonical JSON (sorted keys, no whitespace, UTF-8)."""
    return hashlib.sha256(canonical_json(content).encode("utf-8")).hexdigest()


# --- user edits (Phase 4): strict, nothing is changed behind the user's back --------------


def finalise_edit(
    edit: PlanEdit,
    base: ResearchPlanContent,
    hints: TaskHints,
    policy: LimitPolicy,
    prices: ModelPrices | None = None,
) -> tuple[ResearchPlanContent, ValidationReport]:
    """Validate a user's edited plan and build the content of the new version.

    Raises PlanValidationError listing every problem; the API returns them as a 422.
    """
    problems = structural_problems(edit, policy, check_urls=False)

    queries = [q for s in edit.subtasks for q in s.search_queries]
    seen: set[str] = set()
    dup_queries: list[str] = []
    for q in queries:
        key = _norm_query(q)
        if key in seen and q not in dup_queries:
            dup_queries.append(q)
        seen.add(key)
    if dup_queries:
        problems.append(f"duplicate search queries: {dup_queries}")
    titles = [_norm_query(s.title) for s in edit.subtasks]
    if dup_titles := _duplicates(titles):
        problems.append(f"duplicate subtask titles: {dup_titles}")

    by_name = {f.field_name: f for f in edit.data_fields}
    for name in hints.required_fields:
        if name not in by_name:
            problems.append(
                f"requested field '{name}' must stay in data_fields "
                "(it is required by the task's planning hints)"
            )
        elif not by_name[name].required:
            problems.append(f"requested field '{name}' must stay required")
    if hints.target_count and edit.scope.target_entity_count != hints.target_count:
        problems.append(
            f"scope.target_entity_count must stay {hints.target_count} "
            "(set in the task's planning hints)"
        )

    lim = edit.limits
    target = hints.target_count or edit.scope.target_entity_count
    ceilings = {
        "max_target_entities": (lim.max_target_entities, policy.ceiling_max_target_entities),
        "max_subtasks": (lim.max_subtasks, policy.ceiling_max_subtasks),
        "max_search_queries": (lim.max_search_queries, policy.ceiling_max_search_queries),
        "max_pages_per_entity": (lim.max_pages_per_entity, policy.ceiling_max_pages_per_entity),
        "max_depth": (lim.max_depth, policy.ceiling_max_depth),
        "max_execution_minutes": (lim.max_execution_minutes, policy.ceiling_max_execution_minutes),
        "max_ai_cost_usd": (lim.max_ai_cost_usd, policy.ceiling_max_ai_cost_usd),
    }
    for name, (value, ceiling) in ceilings.items():
        if value > ceiling:
            problems.append(f"limits.{name} = {value:g} is above the system maximum of {ceiling:g}")
    for name, value, hard in (
        ("max_target_entities", lim.max_target_entities, hints.max_target_entities),
        ("max_execution_minutes", lim.max_execution_minutes, hints.max_execution_minutes),
        ("max_ai_cost_usd", lim.max_ai_cost_usd, hints.max_ai_cost_usd),
    ):
        if hard is not None and value > hard:
            problems.append(f"limits.{name} = {value:g} is above the task's hard limit of {hard:g}")
    if lim.max_subtasks < len(edit.subtasks):
        problems.append(f"limits.max_subtasks is below the {len(edit.subtasks)} subtasks")
    if lim.max_search_queries < len(queries):
        problems.append(f"limits.max_search_queries is below the {len(queries)} queries")
    if target and lim.max_target_entities < target and hints.max_target_entities is None:
        problems.append(
            f"limits.max_target_entities ({lim.max_target_entities}) is below the target "
            f"count ({target})"
        )
    if problems:
        raise PlanValidationError(problems)

    report = ValidationReport()
    requested = set(hints.required_fields)
    fields = [_stored(f, user_requested=f.field_name in requested) for f in edit.data_fields]
    suggestions = [_stored(f) for f in edit.suggested_fields]
    verify = list(edit.verification_strategy.fields_requiring_verification)
    for f in fields:
        if f.verification_required and f.field_name not in verify:
            verify.append(f.field_name)
            report.warnings.append(
                f"'{f.field_name}' is marked for verification, so it was added to the "
                "fields to verify."
            )
    verification = edit.verification_strategy.model_copy(
        update={"fields_requiring_verification": verify}
    )
    limits = FinalLimits(**lim.model_dump())
    base_sources = {ls.limit: ls for ls in base.limit_sources}
    base_values = base.limits.model_dump()
    sources = []
    for name in ceilings:
        value = float(getattr(limits, name))
        previous = base_sources.get(name)
        if previous is not None and float(base_values[name]) == value:
            sources.append(previous)
        else:
            sources.append(
                LimitSource(limit=name, value=value, source="user", note="Set in plan review.")
            )
    estimates = estimate_resources(
        limits,
        subtask_count=len(edit.subtasks),
        query_count=len(queries),
        field_count=len(fields),
        target=edit.scope.target_entity_count,
        prices=prices,
    )
    content = ResearchPlanContent(
        title=edit.title,
        objective_summary=edit.objective_summary,
        scope=edit.scope,
        research_questions=edit.research_questions,
        data_fields=fields,
        suggested_fields=suggestions,
        subtasks=edit.subtasks,
        source_strategy=edit.source_strategy,
        verification_strategy=verification,
        limits=limits,
        limit_sources=sources,
        estimates=estimates,
        risks=edit.risks,
    )
    return content, report


# --- plan ↔ task consistency -----------------------------------------------------------
#
# A plan must be about the task it was generated for. This is a deterministic lexical check
# (no AI call): the plan's core text has to share the task's distinctive terms. It catches a
# planner that ignores the request (e.g. a test stub returning a canned plan, or a model
# anchored on an unrelated earlier plan); it is not a judge of plan quality.

_GENERIC_TERMS = frozenset(
    [
        "a",
        "about",
        "above",
        "across",
        "after",
        "again",
        "all",
        "also",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "before",
        "being",
        "below",
        "between",
        "both",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "doing",
        "during",
        "each",
        "either",
        "etc",
        "for",
        "from",
        "further",
        "had",
        "has",
        "have",
        "having",
        "here",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "just",
        "like",
        "make",
        "many",
        "may",
        "more",
        "most",
        "must",
        "my",
        "no",
        "nor",
        "not",
        "now",
        "of",
        "off",
        "on",
        "once",
        "only",
        "or",
        "other",
        "our",
        "out",
        "over",
        "own",
        "per",
        "same",
        "should",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "to",
        "too",
        "under",
        "until",
        "up",
        "very",
        "via",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "whom",
        "why",
        "will",
        "with",
        "within",
        "without",
        "would",
        "you",
        "your",
        "research",
        "researching",
        "plan",
        "plans",
        "planning",
        "study",
        "studies",
        "analysis",
        "analyze",
        "analyse",
        "information",
        "info",
        "data",
        "detail",
        "details",
        "find",
        "finding",
        "identify",
        "identifying",
        "collect",
        "collecting",
        "gather",
        "gathering",
        "list",
        "lists",
        "listing",
        "report",
        "reports",
        "overview",
        "review",
        "summary",
        "source",
        "sources",
        "include",
        "including",
        "includes",
        "provide",
        "provides",
        "using",
        "use",
        "used",
        "based",
        "each",
        "every",
        "top",
        "best",
        "key",
        "main",
        "new",
        "current",
        "recent",
        "latest",
        "comprehensive",
        "thorough",
        "complete",
        "detailed",
        "relevant",
        "important",
        "specific",
        "various",
        "several",
        "different",
        "objective",
        "objectives",
        "task",
        "tasks",
        "goal",
        "goals",
        "question",
        "questions",
        "field",
        "fields",
        "entity",
        "entities",
        "item",
        "items",
        "result",
        "results",
        "value",
        "values",
        "number",
        "count",
        "target",
        "total",
        "verify",
        "verified",
        "verification",
        "official",
        "public",
        "available",
        "information",
    ]
)
_TOKEN = re.compile(r"[a-z0-9]+")


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def significant_terms(*texts: str | None) -> set[str]:
    terms: set[str] = set()
    for text in texts:
        for token in _TOKEN.findall((text or "").lower().replace("_", " ")):
            if len(token) < 3 and not token.isdigit():
                continue
            if token in _GENERIC_TERMS:
                continue
            terms.add(_stem(token))
    return terms


@dataclass(frozen=True)
class TaskContext:
    """What the plan must be about (from the research task, never from the model)."""

    title: str
    objective: str
    notes: str | None = None
    required_fields: tuple[str, ...] = ()
    scope_constraints: str | None = None

    @classmethod
    def from_snapshot(cls, snapshot: dict[str, Any]) -> "TaskContext":
        hints = snapshot.get("hints") or {}
        return cls(
            title=str(snapshot.get("title") or ""),
            objective=str(snapshot.get("objective") or ""),
            notes=snapshot.get("notes"),
            required_fields=tuple(hints.get("required_fields") or ()),
            scope_constraints=hints.get("scope_constraints"),
        )


def _plan_core_text(plan: Any) -> list[str]:
    texts = [plan.title, plan.objective_summary, plan.scope.research_topic]
    texts.append(plan.scope.target_entity_type)
    texts += [q.research_question for q in plan.research_questions]
    texts += [s.title for s in plan.subtasks]
    texts += [q for s in plan.subtasks for q in s.search_queries]
    texts += [f.field_name for f in plan.data_fields]
    return texts


def consistency_problems(plan: Any, task: TaskContext) -> list[str]:
    """Problems if ``plan`` (PlanDraft, PlanEdit or ResearchPlanContent) is not about ``task``."""
    title_terms = significant_terms(task.title)
    task_terms = title_terms | significant_terms(
        task.objective, " ".join(task.required_fields), task.scope_constraints
    )
    plan_terms = significant_terms(*_plan_core_text(plan))
    if len(task_terms) < 3:
        return []  # too little to compare reliably
    shared = task_terms & plan_terms
    needed = max(2, min(5, round(0.2 * len(task_terms))))
    title_missing = len(title_terms) >= 2 and not (title_terms & plan_terms)
    if title_missing or len(shared) < needed:
        expected = ", ".join(sorted(title_terms or task_terms)[:8])
        return [
            f"the plan does not match the research task: the task is about '{task.title[:120]}' "
            f"(key terms: {expected}) but the plan is about '{str(plan.title)[:120]}'. "
            "Plan exactly the research described in research_request; ignore any unrelated "
            "earlier plan"
        ]
    return []
