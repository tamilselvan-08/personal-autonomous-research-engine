"""The local stub planner (tools/stub-llm) answers with a plan about the task it was given.

It used to return one fixed sample plan (Bengaluru AI startups) for every task, which is how
an unrelated plan ended up on a task about AI coding assistants.
"""

import sys
from pathlib import Path

import pytest

from app.domain.research_plan import (
    LimitPolicy,
    TaskContext,
    consistency_problems,
    finalise_plan,
)
from app.schemas.plan import PlanDraft
from app.schemas.task import TaskHints
from app.services.planner_prompt import build_planner_prompt, task_input_snapshot

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools" / "stub-llm"))
from planner_stub import plan_reply  # noqa: E402

TASKS = [
    (
        "AI Coding Assistants - Market Research and Feature Comparison 2026",
        "Compare AI coding assistants available in 2026 by features, pricing and IDE support.",
        {"required_fields": ["product_name", "vendor", "pricing_model"], "target_count": 10},
    ),
    (
        "Bengaluru AI startups",
        "Identify AI startups headquartered in Bengaluru with public funding data.",
        {},
    ),
    ("Electric scooters in Europe", "List electric scooter makers selling in Europe.", {}),
]


def _messages(prompt) -> list[dict]:  # type: ignore[no-untyped-def]
    return [{"role": m.role, "content": m.content} for m in prompt.messages]


@pytest.mark.parametrize(("title", "objective", "hints"), TASKS, ids=["coding", "bengaluru", "ev"])
def test_stub_plan_is_valid_and_about_the_requested_task(title, objective, hints) -> None:  # type: ignore[no-untyped-def]
    snapshot = task_input_snapshot(
        title=title, objective=objective, notes=None, project_name=None, hints=hints
    )
    reply = plan_reply(_messages(build_planner_prompt(task_input=snapshot)))
    draft = PlanDraft.model_validate_json(reply)
    task = TaskContext.from_snapshot(snapshot)
    assert draft.title == title
    assert consistency_problems(draft, task) == []
    content, _ = finalise_plan(draft, TaskHints.model_validate(hints), LimitPolicy(), task=task)
    names = {f.field_name for f in content.data_fields}
    assert set(hints.get("required_fields", [])) <= names


def test_stub_regeneration_stays_on_the_task_and_notes_the_feedback() -> None:
    snapshot = task_input_snapshot(
        title=TASKS[0][0], objective=TASKS[0][1], notes=None, project_name=None, hints={}
    )
    prompt = build_planner_prompt(
        task_input=snapshot, feedback="More focus on pricing", previous_plan_omitted=True
    )
    draft = PlanDraft.model_validate_json(plan_reply(_messages(prompt)))
    assert draft.title == TASKS[0][0]
    assert any("pricing" in r for r in draft.risks.recommendations)
