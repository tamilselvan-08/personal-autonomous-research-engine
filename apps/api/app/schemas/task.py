import re
import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import TaskStatus
from app.schemas.common import ORMModel, strip_or_none
from app.schemas.project import ProjectSummary

TITLE_MAX = 200
OBJECTIVE_MIN = 10
OBJECTIVE_MAX = 5000
DESCRIPTION_MAX = 10000


def _clean_title(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("Title is required.")
    return value


def _clean_objective(value: str) -> str:
    value = value.strip()
    if len(value) < OBJECTIVE_MIN:
        raise ValueError(f"Objective must be at least {OBJECTIVE_MIN} characters.")
    return value


_FIELD_NAME = re.compile(r"[^a-z0-9]+")


def normalize_field_name(value: str) -> str:
    """'Total funding (USD)' -> 'total_funding_usd' (the plan's field-name format)."""
    name = _FIELD_NAME.sub("_", value.strip().lower()).strip("_")
    if name and not name[0].isalpha():
        name = f"f_{name}"
    return name[:60]


class TaskHints(BaseModel):
    """Optional guidance for the planner (PRD §8.2). Limits here are hard limits: the
    planner may stay below them but can never raise them."""

    model_config = ConfigDict(extra="forbid")

    target_count: int | None = Field(default=None, ge=1, le=100_000)
    required_fields: list[str] = Field(default_factory=list, max_length=30)
    verification_requirements: str | None = Field(default=None, max_length=2000)
    scope_constraints: str | None = Field(default=None, max_length=2000)
    max_target_entities: int | None = Field(default=None, ge=1, le=100_000)
    max_execution_minutes: int | None = Field(default=None, ge=1, le=10_080)
    max_ai_cost_usd: float | None = Field(default=None, ge=0, le=10_000)

    @field_validator("required_fields")
    @classmethod
    def _fields(cls, value: list[str]) -> list[str]:
        out: list[str] = []
        for raw in value:
            if len(raw) > 100:
                raise ValueError("Each field name can be at most 100 characters.")
            name = normalize_field_name(raw)
            if not name:
                raise ValueError(f"'{raw}' is not a usable field name.")
            if name not in out:
                out.append(name)
        return out

    @field_validator("verification_requirements", "scope_constraints")
    @classmethod
    def _text(cls, value: str | None) -> str | None:
        return strip_or_none(value)

    def is_empty(self) -> bool:
        return self == TaskHints()


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    objective: str = Field(min_length=OBJECTIVE_MIN, max_length=OBJECTIVE_MAX)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    project_id: uuid.UUID | None = None
    hints: TaskHints = Field(default_factory=TaskHints)

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        return _clean_title(v)

    @field_validator("objective")
    @classmethod
    def _objective(cls, v: str) -> str:
        return _clean_objective(v)

    @field_validator("description")
    @classmethod
    def _description(cls, v: str | None) -> str | None:
        return strip_or_none(v)


class TaskUpdate(BaseModel):
    """Partial update. Send ``project_id: null`` to unassign the project."""

    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)
    objective: str | None = Field(default=None, min_length=OBJECTIVE_MIN, max_length=OBJECTIVE_MAX)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    project_id: uuid.UUID | None = None
    # Replaces all hints. Send {} to clear them.
    hints: TaskHints | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, v: str | None) -> str | None:
        return None if v is None else _clean_title(v)

    @field_validator("objective")
    @classmethod
    def _objective(cls, v: str | None) -> str | None:
        return None if v is None else _clean_objective(v)

    @field_validator("description")
    @classmethod
    def _description(cls, v: str | None) -> str | None:
        return strip_or_none(v)


class TaskOut(ORMModel):
    id: uuid.UUID
    title: str
    objective: str
    description: str | None
    status: TaskStatus
    project_id: uuid.UUID | None
    project: ProjectSummary | None
    hints: TaskHints
    status_changed_at: datetime
    created_at: datetime
    updated_at: datetime
    is_editable: bool
    is_deletable: bool
    # Recurring schedule (read-only here; set with PUT /tasks/{id}/schedule).
    schedule_interval_minutes: int | None = None
    next_run_at: datetime | None = None
    max_runs: int | None = None
    runs_completed: int = 0
    schedule_paused_at: datetime | None = None


SCHEDULE_MIN_MINUTES = 15
SCHEDULE_MAX_MINUTES = 60 * 24 * 366


class ScheduleIn(BaseModel):
    """Run the task every ``interval_minutes`` (at least 15), optionally ``max_runs`` times."""

    model_config = ConfigDict(extra="forbid")

    interval_minutes: int = Field(ge=SCHEDULE_MIN_MINUTES, le=SCHEDULE_MAX_MINUTES)
    max_runs: int | None = Field(default=None, ge=1, le=100_000)
    start_at: datetime | None = Field(
        default=None, description="First run time; defaults to now + interval."
    )

    @field_validator("start_at")
    @classmethod
    def _aware(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is None:
            raise ValueError("start_at must include a timezone")
        return v


class TaskStatusOut(BaseModel):
    id: uuid.UUID
    status: TaskStatus
    status_changed_at: datetime
    allowed_transitions: list[TaskStatus]


class TaskStats(BaseModel):
    total: int
    by_status: dict[TaskStatus, int]
    active: int
    completed: int
    failed: int


class TaskSort(StrEnum):
    UPDATED_DESC = "updated_desc"
    CREATED_DESC = "created_desc"
    CREATED_ASC = "created_asc"
    TITLE_ASC = "title_asc"


class ActivityOut(ORMModel):
    id: uuid.UUID
    action: str
    entity_type: str
    entity_id: uuid.UUID | None
    data: dict[str, Any]
    created_at: datetime


class TaskTitleIn(BaseModel):
    """Rename a task. Allowed in every status: a title is a label, not part of the plan."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=TITLE_MAX)

    @field_validator("title")
    @classmethod
    def _title(cls, value: str) -> str:
        return _clean_title(value)


class TaskProjectIn(BaseModel):
    """Move a task into a project, or out of any project with ``null``."""

    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID | None
