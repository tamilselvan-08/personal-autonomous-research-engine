"""Moving a research task into a project (PUT /tasks/{id}/project) on real PostgreSQL. Unlike
editing, filing a task is allowed in every status."""

from sqlalchemy import text

from tests.ai_helpers import API


def _project(client, name: str = "Startups") -> str:  # type: ignore[no-untyped-def]
    r = client.post(f"{API}/projects", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _move(client, task_id: str, project_id: str | None):  # type: ignore[no-untyped-def]
    return client.put(f"{API}/tasks/{task_id}/project", json={"project_id": project_id})


def test_an_approved_task_can_be_moved_in_and_out(approved, auth_client, factory) -> None:  # type: ignore[no-untyped-def]
    task_id = approved["task"]["id"]
    assert auth_client.get(f"{API}/tasks/{task_id}").json()["is_editable"] is False
    project_id = _project(auth_client)

    r = _move(auth_client, task_id, project_id)
    assert r.status_code == 200, r.text
    assert r.json()["project_id"] == project_id
    assert r.json()["status"] == "approved"  # filing never changes the status
    listed = auth_client.get(f"{API}/tasks", params={"project_id": project_id}).json()
    assert [t["id"] for t in listed["items"]] == [task_id]

    r = _move(auth_client, task_id, None)
    assert r.status_code == 200 and r.json()["project_id"] is None
    with factory() as db:
        events = (
            db.execute(
                text(
                    "SELECT data FROM audit_events WHERE action = 'task.moved' ORDER BY created_at"
                )
            )
            .scalars()
            .all()
        )
    assert [e["to_project_id"] for e in events] == [project_id, None]
    assert events[1]["from_project_id"] == project_id


def test_moving_to_the_same_project_records_nothing(auth_client, factory) -> None:  # type: ignore[no-untyped-def]
    task = auth_client.post(
        f"{API}/tasks", json={"title": "T", "objective": "Find vector databases and prices."}
    ).json()
    assert _move(auth_client, task["id"], None).status_code == 200
    with factory() as db:
        count = db.execute(
            text("SELECT count(*) FROM audit_events WHERE action = 'task.moved'")
        ).scalar_one()
    assert count == 0


def test_only_your_own_tasks_and_projects(auth_client, other_client) -> None:  # type: ignore[no-untyped-def]
    task = auth_client.post(
        f"{API}/tasks", json={"title": "T", "objective": "Find vector databases and prices."}
    ).json()
    theirs = _project(other_client, "Theirs")
    r = _move(auth_client, task["id"], theirs)
    assert r.status_code == 422
    assert _move(other_client, task["id"], None).status_code == 404


def test_body_is_validated(auth_client) -> None:  # type: ignore[no-untyped-def]
    task = auth_client.post(
        f"{API}/tasks", json={"title": "T", "objective": "Find vector databases and prices."}
    ).json()
    url = f"{API}/tasks/{task['id']}/project"
    assert auth_client.put(url, json={}).status_code == 422
    assert auth_client.put(url, json={"project_id": "nope"}).status_code == 422
    assert auth_client.put(url, json={"project_id": None, "x": 1}).status_code == 422
