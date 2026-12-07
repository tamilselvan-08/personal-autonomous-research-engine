"""Phase 4: plan review, editing, comparison, approval, revocation and execution eligibility.

Plans are generated through the real Phase 3 planner and ModelRouter with a scripted model
(no network). Nothing here executes research: the furthest a task gets is ``approved``.
"""

import copy
import threading
import uuid

import pytest
from sqlalchemy import text, update
from sqlalchemy.exc import DBAPIError

from app.ai.router import ModelRouter
from app.api.v1.routes.plans import get_ai_service
from app.core.config import get_settings
from app.core.db import get_engine, get_session_factory
from app.models import ResearchTask, TaskStatus
from app.services import task_service
from app.services.ai_service import AIService
from tests.ai_helpers import API, ScriptedAdapter, add_provider, set_chain
from tests.plan_fixtures import draft_json

OBJECTIVE = "Identify AI startups headquartered in Bengaluru with public funding data."


@pytest.fixture
def adapter(app) -> ScriptedAdapter:  # type: ignore[no-untyped-def]
    scripted = ScriptedAdapter()
    app.dependency_overrides[get_ai_service] = lambda: AIService(
        ModelRouter(
            get_session_factory(), get_settings(), lambda spec: scripted, sleep=lambda s: None
        )
    )
    yield scripted
    app.dependency_overrides.pop(get_ai_service, None)


@pytest.fixture
def plan(auth_client, adapter) -> dict:  # type: ignore[no-untyped-def]
    """A task with hints and a generated plan v1 (status: generated)."""
    p = add_provider(auth_client, "Planner AI", "plan-model", supports_json=True)
    set_chain(auth_client, [p["models"][0]["id"]], role="planner")
    r = auth_client.post(
        f"{API}/tasks",
        json={
            "title": "Bengaluru AI startups",
            "objective": OBJECTIVE,
            "hints": {"required_fields": ["company_name"], "max_execution_minutes": 120},
        },
    )
    task = r.json()
    adapter.script("plan-model", [draft_json()] * 5)
    out = auth_client.post(f"{API}/tasks/{task['id']}/plans/generate").json()
    assert out["version"] == 1, out
    return out


def _review(client, plan_id: str) -> dict:  # type: ignore[no-untyped-def]
    r = client.get(f"{API}/research-plans/{plan_id}/review")
    assert r.status_code == 200, r.text
    return r.json()


def _decide(client, plan_id: str, action: str, expected: str, **extra):  # type: ignore[no-untyped-def]
    return client.post(
        f"{API}/research-plans/{plan_id}/review-decision",
        json={"action": action, "expected_status": expected, **extra},
    )


def _start(client, plan: dict) -> dict:  # type: ignore[no-untyped-def]
    r = _decide(client, plan["id"], "start_review", plan["status"])
    assert r.status_code == 200, r.text
    return r.json()


def _approve(client, plan: dict, **overrides):  # type: ignore[no-untyped-def]
    body = {"plan_version": plan["version"], "content_hash": plan["content_hash"], "confirm": True}
    return client.post(f"{API}/research-plans/{plan['id']}/approve", json=body | overrides)


def _editable(plan: dict) -> dict:
    """The plan's content in PlanEdit shape (what the editor sends)."""
    c = copy.deepcopy(plan["content"])
    for f in c["data_fields"] + c["suggested_fields"]:
        f.pop("user_requested", None)
    for k in ("schema_version", "limit_sources", "estimates"):
        c.pop(k)
    return c


def _save(client, plan: dict, edited: dict, base_hash: str | None = None):  # type: ignore[no-untyped-def]
    return client.put(
        f"{API}/research-plans/{plan['id']}/review",
        json={"base_content_hash": base_hash or plan["content_hash"], "plan": edited},
    )


def _eligibility(client, task_id: str) -> dict:  # type: ignore[no-untyped-def]
    r = client.get(f"{API}/tasks/{task_id}/execution-eligibility")
    assert r.status_code == 200, r.text
    return r.json()


def _task_status(client, task_id: str) -> str:  # type: ignore[no-untyped-def]
    return client.get(f"{API}/tasks/{task_id}").json()["status"]


# --- review retrieval ----------------------------------------------------------------------


def test_review_shows_everything_and_viewing_changes_nothing(auth_client, plan) -> None:
    first = _review(auth_client, plan["id"])
    assert first["plan"]["status"] == "generated"
    assert first["task_objective"] == OBJECTIVE and first["latest_version"] == 1
    assert set(first["allowed_actions"]) == {"start_review", "edit"}
    assert first["active_approval"] is None
    assert first["eligibility"]["eligible"] is False
    assert first["eligibility"]["reasons"][0]["code"] in {"TASK_NOT_APPROVED", "NO_APPROVED_PLAN"}
    # Loading the page twice never moves the plan along (no approval by page load).
    assert _review(auth_client, plan["id"])["plan"]["status"] == "generated"
    assert (
        auth_client.get(f"{API}/research-plans/{plan['id']}/review-history").json()[0]["action"]
        == "plan.generated"
    )


def test_review_decisions_and_stale_state(auth_client, plan) -> None:
    assert _start(auth_client, plan)["status"] == "under_review"
    stale = _decide(auth_client, plan["id"], "request_changes", "generated")
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "PLAN_STATE_CHANGED"
    r = _decide(auth_client, plan["id"], "request_changes", "under_review", comment="Add Pune")
    assert r.status_code == 200 and r.json()["status"] == "changes_requested"
    # Can't approve or reject from changes_requested; can resume review.
    assert _decide(auth_client, plan["id"], "reject", "changes_requested").status_code == 409
    assert _decide(auth_client, plan["id"], "start_review", "changes_requested").status_code == 200
    assert _decide(auth_client, plan["id"], "reject", "under_review").json()["status"] == "rejected"
    history = auth_client.get(f"{API}/research-plans/{plan['id']}/review-history").json()
    actions = [e["action"] for e in history]
    assert actions[:4] == [
        "plan.rejected",
        "plan.review_started",
        "plan.changes_requested",
        "plan.review_started",
    ]
    assert history[2]["details"]["comment"] == "Add Pune"


def test_task_edited_after_planning_is_not_reviewable(auth_client, plan) -> None:
    auth_client.patch(f"{API}/tasks/{plan['task_id']}", json={"title": "Changed"})
    r = _decide(auth_client, plan["id"], "start_review", "generated")
    assert r.status_code == 409 and r.json()["error"]["code"] == "TASK_NOT_REVIEWABLE"
    assert _review(auth_client, plan["id"])["allowed_actions"] == []


# --- editing --------------------------------------------------------------------------------


def test_edit_creates_a_new_version_and_keeps_the_original(auth_client, plan) -> None:
    edited = _editable(plan)
    edited["title"] = "Bengaluru AI startups (reviewed)"
    edited["research_questions"].append(
        {
            "question_id": "q3",
            "research_question": "Which startups raised a round in 2025?",
            "purpose": "Recency",
            "related_fields": ["total_funding_usd"],
        }
    )
    edited["limits"]["max_execution_minutes"] = 60
    r = _save(auth_client, plan, edited)
    assert r.status_code == 201, r.text
    v2 = r.json()
    assert v2["version"] == 2 and v2["source"] == "edited" and v2["status"] == "under_review"
    assert v2["parent_plan_id"] == plan["id"]
    sources = {s["limit"]: s["source"] for s in v2["content"]["limit_sources"]}
    assert sources["max_execution_minutes"] == "user"
    # v1 is superseded but its content and hash are untouched.
    v1 = auth_client.get(f"{API}/research-plans/{plan['id']}").json()
    assert v1["status"] == "superseded" and v1["content_hash"] == plan["content_hash"]
    assert v1["content"] == plan["content"]
    versions = auth_client.get(f"{API}/research-plans/{v2['id']}/versions").json()
    assert [(v["version"], v["status"], v["is_latest"]) for v in versions] == [
        (2, "under_review", True),
        (1, "superseded", False),
    ]
    events = auth_client.get(f"{API}/research-plans/{v2['id']}/review-history").json()
    edit_event = next(e for e in events if e["action"] == "plan.edited")
    assert edit_event["details"]["changed"]["research_questions"] == 1
    assert edit_event["details"]["changed"]["limits"] == ["max_execution_minutes"]


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda c: c["subtasks"].append(copy.deepcopy(c["subtasks"][0])), "duplicate subtask_id"),
        (lambda c: c["subtasks"][1].update(dependencies=["s9"]), "unknown subtasks"),
        (lambda c: c["subtasks"][0].update(dependencies=["s2"]), "cycle"),
        (
            lambda c: c["subtasks"][1].update(search_queries=["Bengaluru AI startups"]),
            "duplicate search queries",
        ),
        (
            lambda c: c.update(
                data_fields=[f for f in c["data_fields"] if f["field_name"] != "company_name"]
            ),
            "requested field 'company_name'",
        ),
        (lambda c: c["limits"].update(max_execution_minutes=500), "above the task's hard limit"),
        (lambda c: c["limits"].update(max_pages_per_entity=900), "above the system maximum"),
        (lambda c: c["limits"].update(max_subtasks=1), "below the 2 subtasks"),
        (
            lambda c: c["risks"].update(recommendations=["Use rotating proxies to avoid IP bans"]),
            "IP or fingerprint evasion",
        ),
    ],
    ids=[
        "dup-subtask",
        "bad-dependency",
        "cycle",
        "dup-query",
        "drop-requested-field",
        "above-hard-limit",
        "above-ceiling",
        "subtask-limit",
        "unsafe",
    ],
)
def test_invalid_edits_are_rejected_with_problems(auth_client, plan, mutate, expected) -> None:  # type: ignore[no-untyped-def]
    edited = _editable(plan)
    mutate(edited)
    r = _save(auth_client, plan, edited)
    assert r.status_code == 422, r.text
    body = r.json()["error"]
    assert body["code"] == "PLAN_VALIDATION_FAILED"
    assert any(expected in p for p in body["details"]["problems"]), body
    assert len(auth_client.get(f"{API}/research-plans/{plan['id']}/versions").json()) == 1


def test_schema_errors_in_edits_are_422(auth_client, plan) -> None:
    edited = _editable(plan)
    edited["subtasks"][0]["priority"] = "urgent"
    r = _save(auth_client, plan, edited)
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_unchanged_and_stale_edits(auth_client, plan) -> None:
    same = _save(auth_client, plan, _editable(plan))
    assert same.status_code == 422 and same.json()["error"]["code"] == "PLAN_UNCHANGED"
    edited = _editable(plan)
    edited["title"] = "New title"
    stale = _save(auth_client, plan, edited, base_hash="0" * 64)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "PLAN_VERSION_STALE"
    assert _save(auth_client, plan, edited).status_code == 201
    edited["title"] = "Another title"
    old = _save(auth_client, plan, edited)  # v1 is no longer the latest
    assert old.status_code == 409 and old.json()["error"]["code"] == "PLAN_VERSION_STALE"


# --- comparison -----------------------------------------------------------------------------


def test_compare_versions(auth_client, plan) -> None:
    edited = _editable(plan)
    edited["data_fields"].append(
        {
            "field_name": "ceo_name",
            "field_description": "CEO",
            "data_type": "string",
            "required": False,
            "verification_required": False,
            "expected_source_types": ["official_website"],
            "extraction_instructions": "From the team page",
        }
    )
    edited["research_questions"] = edited["research_questions"][:1]
    edited["subtasks"][1]["priority"] = "high"
    edited["limits"]["max_depth"] = 1
    edited["verification_strategy"]["min_independent_sources"] = 3
    v2 = _save(auth_client, plan, edited).json()
    diff = auth_client.get(
        f"{API}/research-plans/{v2['id']}/compare", params={"against": plan["id"]}
    ).json()
    assert diff["identical"] is False
    assert diff["data_fields"]["added"] == ["ceo_name"]
    assert diff["research_questions"]["removed"] == ["q2"]
    changed = diff["subtasks"]["changed"][0]
    assert changed["key"] == "s2" and changed["changes"][0]["field"] == "priority"
    assert {c["field"] for c in diff["limits"]} == {"max_depth"}
    assert diff["verification_strategy"][0]["field"] == "min_independent_sources"
    same = auth_client.get(
        f"{API}/research-plans/{plan['id']}/compare", params={"against": plan["id"]}
    ).json()
    assert same["identical"] is True


def test_compare_rejects_versions_of_different_tasks(auth_client, plan, adapter) -> None:
    other_task = auth_client.post(
        f"{API}/tasks", json={"title": "Bengaluru AI startups, second list", "objective": OBJECTIVE}
    ).json()
    other = auth_client.post(f"{API}/tasks/{other_task['id']}/plans/generate").json()
    r = auth_client.get(
        f"{API}/research-plans/{plan['id']}/compare", params={"against": other["id"]}
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "PLAN_COMPARE_MISMATCH"


# --- approval -------------------------------------------------------------------------------


def test_approval_requires_review_confirmation_and_the_exact_hash(auth_client, plan) -> None:
    r = _approve(auth_client, plan)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_PLAN_TRANSITION"
    plan = _start(auth_client, plan)
    no_confirm = auth_client.post(
        f"{API}/research-plans/{plan['id']}/approve",
        json={"plan_version": 1, "content_hash": plan["content_hash"], "confirm": False},
    )
    assert no_confirm.status_code == 422
    wrong_hash = _approve(auth_client, plan, content_hash="f" * 64)
    assert wrong_hash.status_code == 409
    assert wrong_hash.json()["error"]["code"] == "PLAN_CHANGED_SINCE_VIEWED"
    wrong_version = _approve(auth_client, plan, plan_version=7)
    assert wrong_version.json()["error"]["code"] == "PLAN_CHANGED_SINCE_VIEWED"
    assert _task_status(auth_client, plan["task_id"]) == "awaiting_approval"


def test_successful_approval_and_eligibility(auth_client, plan) -> None:
    plan = _start(auth_client, plan)
    r = _approve(auth_client, plan, comment="Looks right")
    assert r.status_code == 201, r.text
    approval = r.json()
    assert approval["status"] == "active" and approval["plan_version"] == 1
    assert approval["content_hash"] == plan["content_hash"]
    assert approval["approved_by_name"] == "Test User" or approval["approved_by_name"]
    assert approval["limits_snapshot"]["max_execution_minutes"] == 90
    assert _task_status(auth_client, plan["task_id"]) == "approved"
    review = _review(auth_client, plan["id"])
    assert review["plan"]["status"] == "approved"
    assert review["active_approval"]["id"] == approval["id"]
    assert review["allowed_actions"] == ["revoke_approval", "edit"]
    elig = _eligibility(auth_client, plan["task_id"])
    assert elig["eligible"] is True and elig["reasons"] == []
    assert elig["approval_id"] == approval["id"] and elig["plan_version"] == 1

    dup = _approve(auth_client, plan)
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "ALREADY_APPROVED"
    history = auth_client.get(f"{API}/research-plans/{plan['id']}/approval-history").json()
    assert len(history) == 1
    # Approval never starts research.
    assert _task_status(auth_client, plan["task_id"]) == "approved"


def test_concurrent_approvals_produce_one(auth_client, plan) -> None:
    plan = _start(auth_client, plan)
    barrier = threading.Barrier(2)
    codes: list[int] = []

    def approve() -> None:
        barrier.wait()
        codes.append(_approve(auth_client, plan).status_code)

    threads = [threading.Thread(target=approve) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(codes) == [201, 409]
    history = auth_client.get(f"{API}/research-plans/{plan['id']}/approval-history").json()
    assert [a["status"] for a in history] == ["active"]


def test_failed_approval_transaction_leaves_nothing_behind(auth_client, plan, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    plan = _start(auth_client, plan)

    def boom(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise RuntimeError("simulated database failure")

    monkeypatch.setattr(task_service, "transition", boom)
    with pytest.raises(RuntimeError, match="simulated"):
        _approve(auth_client, plan)
    monkeypatch.undo()
    assert auth_client.get(f"{API}/research-plans/{plan['id']}/approval-history").json() == []
    assert _review(auth_client, plan["id"])["plan"]["status"] == "under_review"
    assert _task_status(auth_client, plan["task_id"]) == "awaiting_approval"


def test_database_enforces_approval_integrity(auth_client, plan) -> None:
    plan = _start(auth_client, plan)
    approval = _approve(auth_client, plan).json()
    with pytest.raises(DBAPIError, match="does not match plan"), get_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO plan_approvals (id, plan_id, task_id, owner_id, plan_version, "
                "content_hash, status, limits_snapshot) SELECT gen_random_uuid(), plan_id, "
                "task_id, owner_id, plan_version, repeat('b', 64), 'revoked', '{}' "
                "FROM plan_approvals WHERE id = :id"
            ),
            {"id": approval["id"]},
        )
    with pytest.raises(DBAPIError, match="immutable"), get_engine().begin() as conn:
        conn.execute(
            text("UPDATE plan_approvals SET content_hash = repeat('c', 64) WHERE id = :id"),
            {"id": approval["id"]},
        )
    with pytest.raises(DBAPIError), get_engine().begin() as conn:  # only one active per task
        conn.execute(
            text(
                "INSERT INTO plan_approvals (id, plan_id, task_id, owner_id, plan_version, "
                "content_hash, status, limits_snapshot) SELECT gen_random_uuid(), plan_id, "
                "task_id, owner_id, plan_version, content_hash, 'active', '{}' "
                "FROM plan_approvals WHERE id = :id"
            ),
            {"id": approval["id"]},
        )


def test_eligibility_detects_content_altered_after_approval(auth_client, plan) -> None:
    plan = _start(auth_client, plan)
    _approve(auth_client, plan)
    # Simulate tampering that bypasses the application (trigger disabled on purpose).
    with get_engine().begin() as conn:
        conn.execute(text("ALTER TABLE research_plans DISABLE TRIGGER research_plans_immutable"))
        conn.execute(
            text(
                "UPDATE research_plans SET content = jsonb_set(content, '{title}', "
                "'\"Tampered\"') WHERE id = :id"
            ),
            {"id": plan["id"]},
        )
        conn.execute(text("ALTER TABLE research_plans ENABLE TRIGGER research_plans_immutable"))
    elig = _eligibility(auth_client, plan["task_id"])
    assert elig["eligible"] is False
    assert "CONTENT_ALTERED" in {r["code"] for r in elig["reasons"]}


# --- revocation ------------------------------------------------------------------------------


def test_revocation_keeps_the_record_and_ends_eligibility(auth_client, plan) -> None:
    plan = _start(auth_client, plan)
    approval = _approve(auth_client, plan).json()
    missing = auth_client.post(
        f"{API}/research-plans/{plan['id']}/revoke-approval",
        json={"approval_id": str(uuid.uuid4()), "confirm": True},
    )
    assert missing.status_code == 404
    r = auth_client.post(
        f"{API}/research-plans/{plan['id']}/revoke-approval",
        json={"approval_id": approval["id"], "reason": "Scope changed", "confirm": True},
    )
    assert r.status_code == 200, r.text
    revoked = r.json()
    assert revoked["status"] == "revoked" and revoked["revocation_reason"] == "Scope changed"
    assert revoked["revoked_at"] and revoked["revoked_by"]
    assert revoked["approved_at"] == approval["approved_at"]  # original record kept
    assert _task_status(auth_client, plan["task_id"]) == "awaiting_approval"
    assert _review(auth_client, plan["id"])["plan"]["status"] == "approval_revoked"
    elig = _eligibility(auth_client, plan["task_id"])
    assert elig["eligible"] is False and elig["reasons"][-1]["code"] == "APPROVAL_REVOKED"
    again = auth_client.post(
        f"{API}/research-plans/{plan['id']}/revoke-approval",
        json={"approval_id": approval["id"], "confirm": True},
    )
    assert again.status_code == 409 and again.json()["error"]["code"] == "APPROVAL_NOT_ACTIVE"

    # Review again and approve again: a second, separate approval record.
    plan = _start(auth_client, _review(auth_client, plan["id"])["plan"])
    assert _approve(auth_client, plan).status_code == 201
    history = auth_client.get(f"{API}/research-plans/{plan['id']}/approval-history").json()
    assert [a["status"] for a in history] == ["active", "revoked"]
    events = [
        e["action"]
        for e in auth_client.get(f"{API}/research-plans/{plan['id']}/review-history").json()
    ]
    assert "plan.approval_revoked" in events


def test_revocation_is_blocked_once_execution_started(auth_client, plan, db_session) -> None:  # type: ignore[no-untyped-def]
    plan = _start(auth_client, plan)
    approval = _approve(auth_client, plan).json()
    db_session.execute(
        update(ResearchTask)
        .where(ResearchTask.id == uuid.UUID(plan["task_id"]))
        .values(status=TaskStatus.RUNNING)
    )
    db_session.commit()
    r = auth_client.post(
        f"{API}/research-plans/{plan['id']}/revoke-approval",
        json={"approval_id": approval["id"], "confirm": True},
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "PLAN_IN_EXECUTION"


def test_new_version_never_inherits_approval(auth_client, plan) -> None:
    plan = _start(auth_client, plan)
    approval = _approve(auth_client, plan).json()
    edited = _editable(plan)
    edited["title"] = "Edited after approval"
    v2 = _save(auth_client, plan, edited).json()
    assert v2["version"] == 2 and v2["status"] == "under_review"
    history = auth_client.get(f"{API}/research-plans/{v2['id']}/approval-history").json()
    assert history[0]["id"] == approval["id"] and history[0]["status"] == "superseded"
    assert _task_status(auth_client, plan["task_id"]) == "awaiting_approval"
    elig = _eligibility(auth_client, plan["task_id"])
    assert elig["eligible"] is False and elig["reasons"][-1]["code"] == "APPROVAL_SUPERSEDED"
    v1 = auth_client.get(f"{API}/research-plans/{plan['id']}").json()
    assert v1["status"] == "superseded" and v1["content_hash"] == plan["content_hash"]
    # The old version's hash can't approve the new version.
    stale = _approve(auth_client, v2, content_hash=plan["content_hash"])
    assert stale.status_code == 409
    assert _approve(auth_client, v2).status_code == 201


def test_regeneration_supersedes_reviewed_versions(auth_client, plan) -> None:
    plan = _start(auth_client, plan)
    r = auth_client.post(f"{API}/research-plans/{plan['id']}/regenerate", json={})
    assert r.status_code == 201
    versions = auth_client.get(f"{API}/research-plans/{plan['id']}/versions").json()
    assert [(v["version"], v["status"]) for v in versions] == [
        (2, "generated"),
        (1, "superseded"),
    ]
    # Approved tasks must be revoked before regenerating.
    v2 = _start(auth_client, r.json())
    _approve(auth_client, v2)
    blocked = auth_client.post(f"{API}/research-plans/{v2['id']}/regenerate", json={})
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "TASK_NOT_PLANNABLE"


# --- ownership & auth ---------------------------------------------------------------------


def test_other_users_can_not_review_or_approve(auth_client, other_client, plan) -> None:
    pid, tid = plan["id"], plan["task_id"]
    plan = _start(auth_client, plan)
    for method, url, body in [
        ("get", f"/research-plans/{pid}/review", None),
        (
            "put",
            f"/research-plans/{pid}/review",
            {"base_content_hash": plan["content_hash"], "plan": _editable(plan)},
        ),
        (
            "post",
            f"/research-plans/{pid}/review-decision",
            {"action": "reject", "expected_status": "under_review"},
        ),
        ("get", f"/research-plans/{pid}/versions", None),
        ("get", f"/research-plans/{pid}/compare?against={pid}", None),
        (
            "post",
            f"/research-plans/{pid}/approve",
            {"plan_version": 1, "content_hash": plan["content_hash"], "confirm": True},
        ),
        ("get", f"/research-plans/{pid}/approval-history", None),
        ("get", f"/research-plans/{pid}/review-history", None),
        ("get", f"/tasks/{tid}/execution-eligibility", None),
    ]:
        r = getattr(other_client, method)(f"{API}{url}", **({"json": body} if body else {}))
        assert r.status_code == 404, (url, r.status_code, r.text)
    assert _review(auth_client, pid)["plan"]["status"] == "under_review"
    assert _task_status(auth_client, tid) == "awaiting_approval"


def test_review_endpoints_require_authentication(client) -> None:  # type: ignore[no-untyped-def]
    pid = uuid.uuid4()
    assert client.get(f"{API}/research-plans/{pid}/review").status_code == 401
    assert client.post(f"{API}/research-plans/{pid}/approve", json={}).status_code == 401
    assert client.get(f"{API}/tasks/{pid}/execution-eligibility").status_code == 401


# --- end to end ---------------------------------------------------------------------------


def test_generate_review_edit_approve_revoke(auth_client, plan) -> None:
    """Phase 3 → Phase 4: the full path, checking eligibility at every step."""
    tid = plan["task_id"]
    assert _eligibility(auth_client, tid)["eligible"] is False
    v1 = _start(auth_client, plan)
    edited = _editable(v1)
    edited["scope"]["geographic_scope"] = "Bengaluru and Mysuru"
    v2 = _save(auth_client, v1, edited).json()
    assert _eligibility(auth_client, tid)["eligible"] is False
    approval = _approve(auth_client, v2).json()
    elig = _eligibility(auth_client, tid)
    assert elig["eligible"] is True and elig["plan_version"] == 2
    assert elig["content_hash"] == v2["content_hash"]
    # The older version is intact and not approved.
    old = auth_client.get(f"{API}/research-plans/{v1['id']}").json()
    assert old["content"] == plan["content"] and old["status"] == "superseded"
    auth_client.post(
        f"{API}/research-plans/{v2['id']}/revoke-approval",
        json={"approval_id": approval["id"], "confirm": True},
    )
    assert _eligibility(auth_client, tid)["eligible"] is False
    assert _task_status(auth_client, tid) == "awaiting_approval"


def test_a_plan_about_another_topic_cannot_be_approved(auth_client, plan, db_session) -> None:  # type: ignore[no-untyped-def]
    plan = _start(auth_client, plan)
    # The stored task is now about something else (e.g. a plan saved before the check existed).
    db_session.execute(
        update(ResearchTask)
        .where(ResearchTask.id == uuid.UUID(plan["task_id"]))
        .values(
            title="AI Coding Assistants - Market Research and Feature Comparison 2026",
            objective="Compare AI coding assistants in 2026 by features, pricing and IDE support.",
        )
    )
    db_session.commit()
    r = _approve(auth_client, plan)
    assert r.status_code == 422, r.text
    error = r.json()["error"]
    assert error["code"] == "PLAN_TASK_MISMATCH" and error["details"]["problems"]
    assert _task_status(auth_client, plan["task_id"]) == "awaiting_approval"
