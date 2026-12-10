"""Renaming a research task (PUT /tasks/{id}/title) in any status, on real PostgreSQL."""

import pytest
from sqlalchemy import text

from tests.ai_helpers import API


def _rename(client, task_id: str, title: object):  # type: ignore[no-untyped-def]
    return client.put(f"{API}/tasks/{task_id}/title", json={"title": title})


def test_an_approved_task_can_be_renamed(approved, auth_client, factory) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    old = approved["task"]["title"]
    r = _rename(auth_client, task_id, "  Bengaluru AI funding  ")
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Bengaluru AI funding"
    assert r.json()["status"] == "approved"
    assert _rename(auth_client, task_id, "Bengaluru AI funding").status_code == 200  # no-op
    with factory() as db:
        events = (
            db.execute(text("SELECT data FROM audit_events WHERE action = 'task.renamed'"))
            .scalars()
            .all()
        )
    assert events == [{"from": old, "to": "Bengaluru AI funding"}]


@pytest.mark.parametrize("title", ["", "   ", "x" * 201, None])
def test_invalid_titles_are_rejected(approved, auth_client, title) -> None:  # type: ignore[no-untyped-def]
    assert _rename(auth_client, approved["task"]["id"], title).status_code == 422


def test_only_the_owner_can_rename(approved, other_client, auth_client) -> None:  # type: ignore[no-untyped-def]
    assert _rename(other_client, approved["task"]["id"], "Mine now").status_code == 404
    r = auth_client.put(
        f"{API}/tasks/{approved['task']['id']}/title", json={"title": "A", "objective": "x"}
    )
    assert r.status_code == 422  # extra fields are refused
