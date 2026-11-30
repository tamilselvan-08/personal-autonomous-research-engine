"""Structured comparison of two plan versions (Phase 4). Pure: no I/O.

Items in lists are matched by their identifier (field_name, question_id, subtask_id,
category) so a reordered list is not reported as everything changed.
"""

from typing import Any

from pydantic import BaseModel

KEYED_SECTIONS: dict[str, str] = {
    "data_fields": "field_name",
    "suggested_fields": "field_name",
    "research_questions": "question_id",
    "subtasks": "subtask_id",
}
OBJECT_SECTIONS = ("scope", "verification_strategy", "risks")
SCALARS = ("title", "objective_summary")


class FieldChange(BaseModel):
    field: str
    before: Any
    after: Any


class ItemChange(BaseModel):
    key: str
    changes: list[FieldChange]


class ListDiff(BaseModel):
    added: list[str]
    removed: list[str]
    changed: list[ItemChange]


class PlanDiff(BaseModel):
    scalars: list[FieldChange]
    data_fields: ListDiff
    suggested_fields: ListDiff
    research_questions: ListDiff
    subtasks: ListDiff
    source_categories: ListDiff
    scope: list[FieldChange]
    verification_strategy: list[FieldChange]
    limits: list[FieldChange]
    risks: list[FieldChange]
    identical: bool


def _object_changes(before: dict[str, Any], after: dict[str, Any]) -> list[FieldChange]:
    keys = list(dict.fromkeys([*before.keys(), *after.keys()]))
    return [
        FieldChange(field=k, before=before.get(k), after=after.get(k))
        for k in keys
        if before.get(k) != after.get(k)
    ]


def _list_diff(before: list[dict[str, Any]], after: list[dict[str, Any]], key: str) -> ListDiff:
    b = {str(item.get(key)): item for item in before}
    a = {str(item.get(key)): item for item in after}
    changed = [
        ItemChange(key=k, changes=_object_changes(b[k], a[k])) for k in a if k in b and b[k] != a[k]
    ]
    return ListDiff(
        added=[k for k in a if k not in b],
        removed=[k for k in b if k not in a],
        changed=changed,
    )


def diff_plans(before: dict[str, Any], after: dict[str, Any]) -> PlanDiff:
    """Compare two stored plan contents (``ResearchPlanContent`` dumps)."""
    sections = {
        name: _list_diff(before.get(name, []), after.get(name, []), key)
        for name, key in KEYED_SECTIONS.items()
    }
    categories = _list_diff(
        before.get("source_strategy", {}).get("categories", []),
        after.get("source_strategy", {}).get("categories", []),
        "category",
    )
    scalars = [
        FieldChange(field=k, before=before.get(k), after=after.get(k))
        for k in SCALARS
        if before.get(k) != after.get(k)
    ]
    objects = {
        name: _object_changes(before.get(name, {}), after.get(name, {})) for name in OBJECT_SECTIONS
    }
    limits = _object_changes(before.get("limits", {}), after.get("limits", {}))
    notes_before = before.get("source_strategy", {}).get("notes", [])
    notes_after = after.get("source_strategy", {}).get("notes", [])
    if notes_before != notes_after:
        categories.changed.append(
            ItemChange(
                key="notes",
                changes=[FieldChange(field="notes", before=notes_before, after=notes_after)],
            )
        )
    identical = not (
        scalars
        or limits
        or any(objects.values())
        or any(d.added or d.removed or d.changed for d in (*sections.values(), categories))
    )
    return PlanDiff(
        scalars=scalars,
        data_fields=sections["data_fields"],
        suggested_fields=sections["suggested_fields"],
        research_questions=sections["research_questions"],
        subtasks=sections["subtasks"],
        source_categories=categories,
        scope=objects["scope"],
        verification_strategy=objects["verification_strategy"],
        limits=limits,
        risks=objects["risks"],
        identical=identical,
    )
