"""Research planner API against PostgreSQL, with the AI model replaced by a scripted adapter.

The real ModelRouter, usage recorder, validation and repair loop run; only the provider
call is scripted. No network, no keys. These tests never start research: the task can only
reach ``awaiting_approval``.
"""

import threading
import uuid

import pytest
from sqlalchemy import text, update
from sqlalchemy.exc import DBAPIError

from app.ai.errors import ErrorClass
from app.ai.router import ModelRouter
from app.ai.types import CompletionRequest, CompletionResponse, ProviderCallConfig
from app.api.v1.routes.plans import get_ai_service
from app.core.config import get_settings
from app.core.db import get_engine, get_session_factory
from app.models import ResearchTask, TaskStatus
from app.services.ai_service import AIService
from tests.ai_helpers import API, ScriptedAdapter, add_provider, perr, set_chain
from tests.plan_fixtures import draft, draft_json, on_topic_draft_json

OBJECTIVE = "Identify AI startups headquartered in Bengaluru with public funding data."


@pytest.fixture
def adapter(app) -> ScriptedAdapter:  # type: ignore[no-untyped-def]
    """Every planner call in the app goes through this scripted adapter (no sleeping)."""
    scripted = ScriptedAdapter()
    app.dependency_overrides[get_ai_service] = lambda: AIService(
        ModelRouter(
            get_session_factory(), get_settings(), lambda spec: scripted, sleep=lambda s: None
        )
    )
    yield scripted
    app.dependency_overrides.pop(get_ai_service, None)


@pytest.fixture
def planner(auth_client) -> dict:  # type: ignore[no-untyped-def]
    """A provider whose model is the planner's primary."""
    p = add_provider(auth_client, "Planner AI", "plan-model", supports_json=True)
    set_chain(auth_client, [p["models"][0]["id"]], role="planner")
    return p


def _task(client, **hints) -> dict:  # type: ignore[no-untyped-def]
    r = client.post(
        f"{API}/tasks",
        json={"title": "Bengaluru AI startups", "objective": OBJECTIVE, "hints": hints},
    )
    assert r.status_code == 201, r.text
    return r.json()


def _generate(client, task_id: str, **body):  # type: ignore[no-untyped-def]
    return client.post(f"{API}/tasks/{task_id}/plans/generate", json=body or None)


def _status(client, task_id: str) -> str:  # type: ignore[no-untyped-def]
    return client.get(f"{API}/tasks/{task_id}").json()["status"]


# --- generation ---------------------------------------------------------------------------


def test_generate_plan_success(auth_client, planner, adapter) -> None:
    task = _task(auth_client, required_fields=["company_name", "ceo_name"], target_count=25)
    adapter.script("plan-model", [draft_json()])
    r = _generate(auth_client, task["id"])
    assert r.status_code == 201, r.text
    plan = r.json()
    assert plan["version"] == 1 and plan["status"] == "generated" and plan["source"] == "generated"
    assert plan["planner_provider"] == "Planner AI" and plan["planner_model"] == "plan-model"
    assert plan["routing_role"] == "planner"
    assert plan["prompt_version"] == "planner-v2" and plan["schema_version"] == 1
    assert len(plan["content_hash"]) == 64 and plan["is_latest"] is True
    content = plan["content"]
    names = [f["field_name"] for f in content["data_fields"]]
    assert "ceo_name" in names  # requested but missing in the reply: added back
    assert any("ceo_name" in w for w in plan["validation"]["warnings"])
    assert content["estimates"]["kind"] == "estimate"
    assert plan["generation"]["attempts"] == 1
    assert plan["input_snapshot"]["objective"] == OBJECTIVE
    # Plan ready for review; nothing executes.
    assert _status(auth_client, task["id"]) == "awaiting_approval"
    # The task's own objective is untouched.
    assert auth_client.get(f"{API}/tasks/{task['id']}").json()["objective"] == OBJECTIVE


def test_planner_call_uses_planner_role_json_mode_and_untrusted_wrapping(
    auth_client, planner, adapter
) -> None:
    task = _task(auth_client)
    adapter.script("plan-model", [draft_json()])
    assert _generate(auth_client, task["id"]).status_code == 201
    model, request, key = adapter.calls[0]
    assert model == "plan-model" and key  # the planner chain's model, with its key
    assert request.json_mode is True
    system, user = request.messages[0].content, request.messages[-1].content
    assert "research planner" in system and '"subtasks"' in system  # rules + JSON schema
    assert "<<<UNTRUSTED_" in user and OBJECTIVE in user
    usage = auth_client.get(f"{API}/usage/records").json()["items"]
    assert usage[0]["role"] == "planner"


def test_default_chain_is_used_and_recorded_when_planner_has_none(auth_client, adapter) -> None:
    p = add_provider(auth_client, "Default AI", "default-model", supports_json=True)
    set_chain(auth_client, [p["models"][0]["id"]], role="default")
    adapter.script("default-model", [draft_json()])
    plan = _generate(auth_client, _task(auth_client)["id"]).json()
    assert plan["planner_model"] == "default-model" and plan["routing_role"] == "default"


def test_no_planner_configured(auth_client, adapter) -> None:
    task = _task(auth_client)
    r = _generate(auth_client, task["id"])
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "PLANNER_NOT_CONFIGURED"
    assert "Planner role" in r.json()["error"]["message"]
    assert _status(auth_client, task["id"]) == "draft"  # released
    assert adapter.calls == []


def test_disabled_planner_provider(auth_client, planner, adapter) -> None:
    auth_client.post(f"{API}/providers/{planner['id']}/disable")
    task = _task(auth_client)
    r = _generate(auth_client, task["id"])
    assert r.status_code == 503 and r.json()["error"]["code"] == "PLANNER_UNAVAILABLE"
    assert adapter.calls == [] and _status(auth_client, task["id"]) == "draft"


def test_invalid_output_is_repaired(auth_client, planner, adapter) -> None:
    broken = draft()
    broken["subtasks"][1]["dependencies"] = ["s9"]  # unknown subtask: semantic problem
    adapter.script("plan-model", ["not json at all", draft_json(**broken), draft_json()])
    r = _generate(auth_client, _task(auth_client)["id"])
    assert r.status_code == 201, r.text
    assert r.json()["validation"]["repairs"] == 2
    assert r.json()["generation"]["attempts"] == 3
    # The repair request told the model what was wrong.
    assert "depends on unknown subtasks" in adapter.calls[2][1].messages[-1].content


def test_invalid_output_after_repairs_is_not_saved(auth_client, planner, adapter) -> None:
    task = _task(auth_client)
    adapter.script("plan-model", ["{}", "{}", "{}"])  # 1 call + 2 repairs, all invalid
    r = _generate(auth_client, task["id"])
    assert r.status_code == 502
    body = r.json()["error"]
    assert body["code"] == "PLAN_INVALID_OUTPUT"
    assert body["details"]["error_class"] == "invalid_response"
    assert len(adapter.calls) == 3  # bounded
    assert auth_client.get(f"{API}/tasks/{task['id']}/plans").json() == []
    assert _status(auth_client, task["id"]) == "draft"


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (perr(ErrorClass.AUTH, 401), 409, "PLANNER_PROVIDER_ERROR"),
        (perr(ErrorClass.CONTEXT_LENGTH, 400), 422, "PLANNER_REQUEST_REJECTED"),
        (perr(ErrorClass.TIMEOUT), 504, "PLANNER_TIMEOUT"),
        (perr(ErrorClass.SERVER_ERROR, 503), 503, "PLANNER_UNAVAILABLE"),
        (perr(ErrorClass.RATE_LIMITED, 429), 503, "PLANNER_RATE_LIMITED"),
    ],
    ids=["auth", "rejected", "timeout", "retries-exhausted", "rate-limited"],
)
def test_provider_failures(auth_client, planner, adapter, error, status, code) -> None:  # type: ignore[no-untyped-def]
    task = _task(auth_client)
    adapter.script("plan-model", [error] * 5)
    r = _generate(auth_client, task["id"])
    assert r.status_code == status, r.text
    assert r.json()["error"]["code"] == code
    assert "simulated" in r.json()["error"]["details"]["attempts"][0]["message"]
    assert "Traceback" not in r.text
    assert _status(auth_client, task["id"]) == "draft"
    if error.error_class is ErrorClass.SERVER_ERROR:
        assert len(adapter.calls) == 3  # first try + 2 retries (policy), then stop


def test_fallback_model_answers_when_primary_fails(auth_client, adapter) -> None:
    a = add_provider(auth_client, "Primary", "model-a", supports_json=True)
    b = add_provider(auth_client, "Backup", "model-b", supports_json=True)
    set_chain(auth_client, [a["models"][0]["id"], b["models"][0]["id"]], role="planner")
    adapter.script("model-a", [perr(ErrorClass.SERVER_ERROR, 503)] * 3)
    adapter.script("model-b", [draft_json()])
    plan = _generate(auth_client, _task(auth_client)["id"]).json()
    assert plan["planner_model"] == "model-b" and plan["generation"]["used_fallback"] is True


# --- versioning ----------------------------------------------------------------------------


def test_regeneration_creates_a_new_version_and_keeps_the_old(
    auth_client, planner, adapter
) -> None:
    task = _task(auth_client)
    adapter.script("plan-model", [draft_json(), draft_json(title="Version two")])
    v1 = _generate(auth_client, task["id"]).json()
    r = auth_client.post(
        f"{API}/research-plans/{v1['id']}/regenerate", json={"feedback": "Add founding year"}
    )
    assert r.status_code == 201, r.text
    v2 = r.json()
    assert v2["version"] == 2 and v2["source"] == "regenerated"
    assert v2["parent_plan_id"] == v1["id"] and v2["feedback"] == "Add founding year"
    assert v2["content_hash"] != v1["content_hash"]
    prompt = adapter.calls[1][1].messages[-1].content
    assert "Add founding year" in prompt and "previous_plan_version" in prompt

    versions = auth_client.get(f"{API}/tasks/{task['id']}/plans").json()
    assert [v["version"] for v in versions] == [2, 1]
    old = auth_client.get(f"{API}/research-plans/{v1['id']}").json()
    assert old["content_hash"] == v1["content_hash"] and old["is_latest"] is False
    latest = auth_client.get(f"{API}/tasks/{task['id']}/plans/latest").json()
    assert latest["id"] == v2["id"] and latest["is_latest"] is True
    same = auth_client.get(f"{API}/tasks/{task['id']}/plans/{v1['id']}").json()
    assert same["content"] == v1["content"]


def test_generating_again_without_regenerate_is_also_a_new_version(
    auth_client, planner, adapter
) -> None:
    task = _task(auth_client)
    adapter.script("plan-model", [draft_json(), draft_json()])
    assert _generate(auth_client, task["id"]).json()["version"] == 1
    again = _generate(auth_client, task["id"]).json()
    assert again["version"] == 2 and again["source"] == "generated"
    # Same input and reply → same content → same hash (deterministic).
    first = auth_client.get(f"{API}/tasks/{task['id']}/plans").json()[1]
    assert again["content_hash"] == first["content_hash"]


def test_plan_versions_are_immutable_in_the_database(auth_client, planner, adapter) -> None:
    adapter.script("plan-model", [draft_json()])
    plan = _generate(auth_client, _task(auth_client)["id"]).json()
    with pytest.raises(DBAPIError, match="immutable"), get_engine().begin() as conn:
        conn.execute(
            text("UPDATE research_plans SET content = '{}'::jsonb WHERE id = :id"),
            {"id": plan["id"]},
        )
    with get_engine().begin() as conn:  # status may change in later phases
        conn.execute(
            text("UPDATE research_plans SET updated_at = now() WHERE id = :id"), {"id": plan["id"]}
        )


def test_editing_the_task_returns_it_to_draft_and_keeps_plans(
    auth_client, planner, adapter
) -> None:
    task = _task(auth_client)
    adapter.script("plan-model", [draft_json()])
    _generate(auth_client, task["id"])
    r = auth_client.patch(
        f"{API}/tasks/{task['id']}", json={"objective": OBJECTIVE + " Include Pune."}
    )
    assert r.status_code == 200 and r.json()["status"] == "draft"
    assert len(auth_client.get(f"{API}/tasks/{task['id']}/plans").json()) == 1


# --- task state and concurrency -----------------------------------------------------------


@pytest.mark.parametrize("status", [TaskStatus.APPROVED, TaskStatus.RUNNING, TaskStatus.QUEUED])
def test_only_draft_or_awaiting_approval_tasks_can_be_planned(
    auth_client, planner, adapter, db_session, status
) -> None:  # type: ignore[no-untyped-def]
    task = _task(auth_client)
    db_session.execute(
        update(ResearchTask).where(ResearchTask.id == uuid.UUID(task["id"])).values(status=status)
    )
    db_session.commit()
    r = _generate(auth_client, task["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "TASK_NOT_PLANNABLE"
    assert adapter.calls == []


def test_generation_in_progress_is_rejected(auth_client, planner, adapter, db_session) -> None:  # type: ignore[no-untyped-def]
    task = _task(auth_client)
    db_session.execute(
        update(ResearchTask)
        .where(ResearchTask.id == uuid.UUID(task["id"]))
        .values(status=TaskStatus.PLANNING)
    )
    db_session.commit()
    r = _generate(auth_client, task["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "PLAN_GENERATION_IN_PROGRESS"


def test_stale_planning_is_recovered(auth_client, planner, adapter, db_session) -> None:  # type: ignore[no-untyped-def]
    task = _task(auth_client)
    db_session.execute(
        text(
            "UPDATE research_tasks SET status = 'planning', "
            "status_changed_at = now() - interval '1 hour' WHERE id = :id"
        ),
        {"id": task["id"]},
    )
    db_session.commit()
    adapter.script("plan-model", [draft_json()])
    assert _generate(auth_client, task["id"]).status_code == 201


class _BlockingAdapter(ScriptedAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()

    def complete(self, cfg: ProviderCallConfig, request: CompletionRequest) -> CompletionResponse:
        self.entered.set()
        assert self.release.wait(20)
        return super().complete(cfg, request)


def test_concurrent_generation_for_the_same_task(app, auth_client, planner) -> None:  # type: ignore[no-untyped-def]
    blocking = _BlockingAdapter()
    blocking.script("plan-model", [draft_json()])
    app.dependency_overrides[get_ai_service] = lambda: AIService(
        ModelRouter(get_session_factory(), get_settings(), lambda spec: blocking)
    )
    task = _task(auth_client)
    results: dict[str, int] = {}
    worker = threading.Thread(
        target=lambda: results.update(first=_generate(auth_client, task["id"]).status_code)
    )
    worker.start()
    try:
        assert blocking.entered.wait(20)  # first request is inside the model call
        second = _generate(auth_client, task["id"])
        assert second.status_code == 409
        assert second.json()["error"]["code"] == "PLAN_GENERATION_IN_PROGRESS"
        assert _status(auth_client, task["id"]) == "planning"
        # A task being planned can't be deleted or edited meanwhile.
        assert auth_client.delete(f"{API}/tasks/{task['id']}").status_code == 409
    finally:
        blocking.release.set()
        worker.join(30)
        app.dependency_overrides.pop(get_ai_service, None)
    assert results["first"] == 201
    assert len(auth_client.get(f"{API}/tasks/{task['id']}/plans").json()) == 1


# --- ownership -----------------------------------------------------------------------------


def test_plans_are_owner_scoped(auth_client, other_client, planner, adapter) -> None:
    task = _task(auth_client)
    adapter.script("plan-model", [draft_json()])
    plan = _generate(auth_client, task["id"]).json()
    tid, pid = task["id"], plan["id"]
    assert _generate(other_client, tid).status_code == 404
    assert other_client.get(f"{API}/tasks/{tid}/plans").status_code == 404
    assert other_client.get(f"{API}/tasks/{tid}/plans/latest").status_code == 404
    assert other_client.get(f"{API}/tasks/{tid}/plans/{pid}").status_code == 404
    assert other_client.get(f"{API}/research-plans/{pid}").status_code == 404
    assert other_client.post(f"{API}/research-plans/{pid}/regenerate").status_code == 404
    assert len(adapter.calls) == 1  # no model call for the other user


def test_requires_authentication(client) -> None:  # type: ignore[no-untyped-def]
    some = uuid.uuid4()
    assert client.post(f"{API}/tasks/{some}/plans/generate").status_code == 401
    assert client.get(f"{API}/tasks/{some}/plans").status_code == 401
    assert client.get(f"{API}/research-plans/{some}").status_code == 401


def test_missing_task_and_plan(auth_client, adapter) -> None:
    some = uuid.uuid4()
    assert _generate(auth_client, str(some)).status_code == 404
    task = _task(auth_client)
    r = auth_client.get(f"{API}/tasks/{task['id']}/plans/latest")
    assert r.status_code == 404 and r.json()["error"]["code"] == "PLAN_NOT_FOUND"
    assert auth_client.get(f"{API}/research-plans/{some}").status_code == 404
    assert auth_client.get(f"{API}/tasks/{task['id']}/plans/{some}").status_code == 404


def test_plan_of_another_task_is_not_served_under_this_task(auth_client, planner, adapter) -> None:
    a, b = _task(auth_client), _task(auth_client)
    adapter.script("plan-model", [draft_json()])
    plan = _generate(auth_client, a["id"]).json()
    assert auth_client.get(f"{API}/tasks/{b['id']}/plans/{plan['id']}").status_code == 404


def test_feedback_is_validated(auth_client, planner, adapter) -> None:
    task = _task(auth_client)
    r = _generate(auth_client, task["id"], feedback="x" * 2001)
    assert r.status_code == 422 and adapter.calls == []


# --- plan-task consistency (the plan must be about this task) -----------------------------

CODING_TITLE = "AI Coding Assistants - Market Research and Feature Comparison 2026"
CODING_OBJECTIVE = (
    "Compare AI coding assistants available in 2026 by features, pricing and IDE support."
)


def _coding_task(client) -> dict:  # type: ignore[no-untyped-def]
    r = client.post(f"{API}/tasks", json={"title": CODING_TITLE, "objective": CODING_OBJECTIVE})
    assert r.status_code == 201, r.text
    return r.json()


def test_off_topic_reply_is_repaired_and_the_plan_is_saved_for_this_task(
    auth_client, planner, adapter
) -> None:
    task = _coding_task(auth_client)
    adapter.script(
        "plan-model", [draft_json(), on_topic_draft_json(CODING_TITLE, CODING_OBJECTIVE)]
    )
    r = _generate(auth_client, task["id"])
    assert r.status_code == 201, r.text
    plan = r.json()
    assert len(adapter.calls) == 2  # the Bengaluru plan was sent back for correction
    repair = adapter.calls[1][1].messages[-1].content
    assert "does not match the research task" in repair
    assert plan["task_id"] == task["id"]
    assert plan["content"]["title"] == CODING_TITLE
    assert plan["input_snapshot"]["title"] == CODING_TITLE


def test_off_topic_plan_is_rejected_with_a_clear_error(auth_client, planner, adapter) -> None:
    task = _coding_task(auth_client)
    adapter.script("plan-model", [draft_json()] * 3)
    r = _generate(auth_client, task["id"])
    assert r.status_code == 422, r.text
    error = r.json()["error"]
    assert error["code"] == "PLAN_TASK_MISMATCH"
    assert "different topic" in error["message"] and "Nothing was saved" in error["message"]
    assert len(adapter.calls) == 3  # first call + 2 repairs, then stop
    assert auth_client.get(f"{API}/tasks/{task['id']}/plans").json() == []
    assert _status(auth_client, task["id"]) == "draft"


def test_regeneration_uses_the_current_task_and_drops_an_unrelated_previous_plan(
    auth_client, planner, adapter
) -> None:
    task = _task(auth_client)
    adapter.script(
        "plan-model", [draft_json(), on_topic_draft_json(CODING_TITLE, CODING_OBJECTIVE)]
    )
    v1 = _generate(auth_client, task["id"]).json()
    # The task is rewritten to a different topic; v1 (Bengaluru) no longer matches it.
    r = auth_client.patch(
        f"{API}/tasks/{task['id']}", json={"title": CODING_TITLE, "objective": CODING_OBJECTIVE}
    )
    assert r.status_code == 200, r.text
    r = auth_client.post(
        f"{API}/research-plans/{v1['id']}/regenerate", json={"feedback": "Focus on pricing"}
    )
    assert r.status_code == 201, r.text
    prompt = adapter.calls[1][1].messages[-1].content
    assert CODING_TITLE in prompt and CODING_OBJECTIVE in prompt and "Focus on pricing" in prompt
    assert "previous_plan_version" not in prompt and "Bengaluru" not in prompt
    v2 = r.json()
    assert v2["task_id"] == task["id"] and v2["content"]["title"] == CODING_TITLE
