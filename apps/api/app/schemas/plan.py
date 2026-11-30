"""Research plan schema (Pydantic v2) and plan API models.

Two layers:

* ``PlanDraft`` — what the planner model must return. Structure only; every list and string
  is bounded so a reply can't grow without limit.
* ``ResearchPlanContent`` — what PARE stores: the draft after deterministic validation,
  plus limits finalised by code and resource estimates computed by code (PRD FR-PLN-003:
  estimates are never invented by the model).

Plan metadata (id, version, provider, model, hash, timestamps) lives in table columns and
in ``ResearchPlanOut``; it is never part of the hashed content.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.models.enums import ApprovalStatus, PlanSource, PlanStatus

SCHEMA_VERSION = 1

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Identifier = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[a-z][a-z0-9_]{0,39}$")
]
FieldName = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[a-z][a-z0-9_]{0,59}$")
]
Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]

# PRD §8.3 field types.
DataType = Literal[
    "string",
    "text",
    "integer",
    "number",
    "money",
    "percent",
    "date",
    "url",
    "email",
    "boolean",
    "enum",
    "list[string]",
    "list[person_name]",
]
SourceCategoryName = Literal[
    "official_website",
    "official_documentation",
    "government_regulatory",
    "academic",
    "news",
    "industry_directory",
    "company_filings",
    "secondary_aggregator",
    "other",
]
Level = Literal["high", "medium", "low"]


class _Strict(BaseModel):
    # Unknown keys are rejected so a reply can't smuggle extra content into a plan.
    model_config = ConfigDict(extra="forbid")


class PlanScope(_Strict):
    research_topic: ShortText
    geographic_scope: ShortText | None = None
    time_period: ShortText | None = None
    target_entity_count: int | None = Field(default=None, ge=1, le=100_000)
    target_entity_type: ShortText | None = None
    inclusion_criteria: list[ShortText] = Field(default_factory=list, max_length=15)
    exclusion_criteria: list[ShortText] = Field(default_factory=list, max_length=15)
    assumptions: list[ShortText] = Field(default_factory=list, max_length=15)
    limitations: list[ShortText] = Field(default_factory=list, max_length=15)


class ResearchQuestion(_Strict):
    question_id: Identifier
    research_question: ShortText
    purpose: ShortText
    related_fields: list[FieldName] = Field(default_factory=list, max_length=20)


class DataField(_Strict):
    field_name: FieldName
    field_description: ShortText
    data_type: DataType
    required: bool
    verification_required: bool
    expected_source_types: list[SourceCategoryName] = Field(default_factory=list, max_length=6)
    extraction_instructions: ShortText


class Subtask(_Strict):
    subtask_id: Identifier
    title: ShortText
    description: LongText
    objective: ShortText
    search_queries: list[Query] = Field(default_factory=list, max_length=10)
    target_entities: list[ShortText] = Field(default_factory=list, max_length=20)
    required_fields: list[FieldName] = Field(default_factory=list, max_length=40)
    expected_output: ShortText
    source_requirements: list[ShortText] = Field(default_factory=list, max_length=10)
    dependencies: list[Identifier] = Field(default_factory=list, max_length=10)
    priority: Level


class SourceCategory(_Strict):
    category: SourceCategoryName
    why_relevant: ShortText
    information_provided: ShortText
    expected_reliability: Level
    independent_verification_required: bool


class SourceStrategy(_Strict):
    categories: list[SourceCategory] = Field(min_length=1, max_length=12)
    notes: list[ShortText] = Field(default_factory=list, max_length=10)


class VerificationStrategy(_Strict):
    fields_requiring_verification: list[FieldName] = Field(default_factory=list, max_length=40)
    min_independent_sources: int = Field(ge=1, le=5)
    source_independence_rules: list[ShortText] = Field(default_factory=list, max_length=10)
    conflict_detection: list[ShortText] = Field(default_factory=list, max_length=10)
    missing_data_handling: list[ShortText] = Field(default_factory=list, max_length=10)
    evidence_requirements: list[ShortText] = Field(default_factory=list, max_length=10)
    confidence_criteria: list[ShortText] = Field(default_factory=list, max_length=10)


class ProposedLimits(_Strict):
    """The planner's proposal. Code finalises it against user limits and system ceilings."""

    max_target_entities: int | None = Field(default=None, ge=1, le=100_000)
    max_subtasks: int | None = Field(default=None, ge=1, le=100)
    max_search_queries: int | None = Field(default=None, ge=1, le=1000)
    max_pages_per_entity: int | None = Field(default=None, ge=1, le=1000)
    max_depth: int | None = Field(default=None, ge=0, le=10)
    max_execution_minutes: int | None = Field(default=None, ge=1, le=10_080)
    max_ai_cost_usd: float | None = Field(default=None, ge=0, le=10_000)
    stop_conditions: list[ShortText] = Field(default_factory=list, max_length=10)


class RisksAndRecommendations(_Strict):
    research_difficulties: list[ShortText] = Field(default_factory=list, max_length=10)
    data_availability_risks: list[ShortText] = Field(default_factory=list, max_length=10)
    source_reliability_risks: list[ShortText] = Field(default_factory=list, max_length=10)
    ambiguous_requirements: list[ShortText] = Field(default_factory=list, max_length=10)
    duplication_risks: list[ShortText] = Field(default_factory=list, max_length=10)
    scope_limitations: list[ShortText] = Field(default_factory=list, max_length=10)
    recommendations: list[ShortText] = Field(default_factory=list, max_length=10)


class PlanDraft(_Strict):
    """The JSON object the planner model must return."""

    title: ShortText
    objective_summary: LongText
    scope: PlanScope
    research_questions: list[ResearchQuestion] = Field(min_length=1, max_length=15)
    data_fields: list[DataField] = Field(min_length=1, max_length=40)
    # Extra fields the planner thinks would help; shown separately, never replacing
    # requested ones.
    suggested_fields: list[DataField] = Field(default_factory=list, max_length=10)
    subtasks: list[Subtask] = Field(min_length=1, max_length=20)
    source_strategy: SourceStrategy
    verification_strategy: VerificationStrategy
    limits: ProposedLimits
    risks: RisksAndRecommendations


class EditLimits(_Strict):
    """Limits as set by the user in the review editor (all required)."""

    max_target_entities: int = Field(ge=1, le=100_000)
    max_subtasks: int = Field(ge=1, le=100)
    max_search_queries: int = Field(ge=1, le=1000)
    max_pages_per_entity: int = Field(ge=1, le=1000)
    max_depth: int = Field(ge=0, le=10)
    max_execution_minutes: int = Field(ge=1, le=10_080)
    max_ai_cost_usd: float = Field(ge=0, le=10_000)
    stop_conditions: list[ShortText] = Field(default_factory=list, max_length=10)


class PlanEdit(_Strict):
    """A plan as edited by the user (Phase 4). Same sections as PlanDraft; limits are final
    values. Which fields were requested and the estimates are derived by PARE."""

    title: ShortText
    objective_summary: LongText
    scope: PlanScope
    research_questions: list[ResearchQuestion] = Field(min_length=1, max_length=15)
    data_fields: list[DataField] = Field(min_length=1, max_length=40)
    suggested_fields: list[DataField] = Field(default_factory=list, max_length=10)
    subtasks: list[Subtask] = Field(min_length=1, max_length=20)
    source_strategy: SourceStrategy
    verification_strategy: VerificationStrategy
    limits: EditLimits
    risks: RisksAndRecommendations


# --- what PARE stores ---------------------------------------------------------------------


class StoredDataField(DataField):
    user_requested: bool = False


class FinalLimits(_Strict):
    max_target_entities: int
    max_subtasks: int
    max_search_queries: int
    max_pages_per_entity: int
    max_depth: int
    max_execution_minutes: int
    max_ai_cost_usd: float
    stop_conditions: list[ShortText]


class LimitSource(_Strict):
    """Where each final limit came from, so defaults are visible as assumptions."""

    limit: str
    value: float
    source: Literal["user", "planner", "default", "ceiling", "plan_size"]
    note: str | None = None


class EstimateRange(_Strict):
    low: float
    high: float
    unit: str


class ResourceEstimates(_Strict):
    """Computed by PARE from the plan's parameters — not measured, not from the model."""

    kind: Literal["estimate"] = "estimate"
    subtask_count: int
    search_query_count: int
    target_entities: int
    potential_sources: EstimateRange
    pages_to_fetch: EstimateRange
    extracted_values: EstimateRange
    duration_minutes: EstimateRange
    ai_cost_usd: EstimateRange | None
    ai_cost_basis: str
    basis: list[str]


class ResearchPlanContent(_Strict):
    """A validated plan as stored in research_plans.content (and hashed)."""

    schema_version: Literal[1] = SCHEMA_VERSION
    title: ShortText
    objective_summary: LongText
    scope: PlanScope
    research_questions: list[ResearchQuestion]
    data_fields: list[StoredDataField]
    suggested_fields: list[StoredDataField]
    subtasks: list[Subtask]
    source_strategy: SourceStrategy
    verification_strategy: VerificationStrategy
    limits: FinalLimits
    limit_sources: list[LimitSource]
    estimates: ResourceEstimates
    risks: RisksAndRecommendations


# --- API models ---------------------------------------------------------------------------


class PlanGenerateIn(BaseModel):
    # Optional guidance for this generation ("add GitHub stars as a field").
    feedback: str | None = Field(default=None, max_length=2000)


class PlanValidationOut(BaseModel):
    warnings: list[str]
    repairs: int


class PlanGenerationOut(BaseModel):
    """Measured for the generation call (all attempts), not an estimate."""

    attempts: int
    latency_ms: int
    input_tokens: int | None
    output_tokens: int | None
    est_cost_usd: str | None
    used_fallback: bool


class ResearchPlanSummaryOut(BaseModel):
    id: uuid.UUID
    task_id: uuid.UUID
    version: int
    status: PlanStatus
    source: PlanSource
    title: str
    content_hash: str
    planner_provider: str
    planner_model: str
    routing_role: str
    created_at: datetime


class ResearchPlanOut(ResearchPlanSummaryOut):
    parent_plan_id: uuid.UUID | None
    schema_version: int
    prompt_version: str
    feedback: str | None
    objective_summary: str
    content: ResearchPlanContent
    validation: PlanValidationOut
    generation: PlanGenerationOut
    input_snapshot: dict
    is_latest: bool


# --- review & approval (Phase 4) ------------------------------------------------------


class PlanSaveIn(BaseModel):
    """Save an edited plan as a new version. ``base_content_hash`` is the hash of the version
    the user edited: if it is no longer the latest, the save is rejected (stale edit)."""

    base_content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    plan: PlanEdit
    change_summary: str | None = Field(default=None, max_length=500)


class ReviewDecisionIn(BaseModel):
    action: Literal["start_review", "request_changes", "reject"]
    # The status the user saw; a mismatch means someone else acted first (409).
    expected_status: PlanStatus
    comment: str | None = Field(default=None, max_length=2000)


class ApproveIn(BaseModel):
    """What the user saw and confirmed. Both must match the stored version exactly."""

    plan_version: int = Field(ge=1)
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirm: Literal[True]
    comment: str | None = Field(default=None, max_length=2000)


class RevokeIn(BaseModel):
    approval_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=2000)
    confirm: Literal[True]


class ApprovalOut(BaseModel):
    id: uuid.UUID
    plan_id: uuid.UUID
    task_id: uuid.UUID
    plan_version: int
    content_hash: str
    status: ApprovalStatus
    approved_by: uuid.UUID | None
    approved_by_name: str | None
    approved_at: datetime
    limits_snapshot: dict
    revoked_at: datetime | None
    revoked_by: uuid.UUID | None
    revoked_by_name: str | None
    revocation_reason: str | None
    superseded_at: datetime | None


class ReviewEventOut(BaseModel):
    id: uuid.UUID
    action: str
    plan_id: uuid.UUID | None
    plan_version: int | None
    actor_name: str | None
    details: dict
    created_at: datetime


class PlanVersionOut(ResearchPlanSummaryOut):
    parent_plan_id: uuid.UUID | None
    status_changed_at: datetime
    is_latest: bool
    is_approved: bool


class EligibilityReason(BaseModel):
    code: str
    message: str


class EligibilityOut(BaseModel):
    """Whether a task could be executed by a future phase. Nothing is executed."""

    task_id: uuid.UUID
    eligible: bool
    plan_id: uuid.UUID | None
    plan_version: int | None
    approval_id: uuid.UUID | None
    content_hash: str | None
    reasons: list[EligibilityReason]
    checked_at: datetime


class PlanReviewOut(BaseModel):
    plan: ResearchPlanOut
    status_changed_at: datetime
    updated_at: datetime
    task_title: str
    task_objective: str
    task_status: str
    # Requirements the editor must preserve (requested fields, target count, hard limits).
    task_hints: dict
    latest_version: int
    allowed_actions: list[str]
    active_approval: ApprovalOut | None
    eligibility: EligibilityOut
