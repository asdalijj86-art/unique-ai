"""Task distribution engine API tests (Master Plan 1, Phase 7, plan §4).

Covers: POST /api/tasks/distribute (owner-only; simple request → 1
subtask / 1 agent; complex request → multiple subtasks with
dependencies, combined answer, per-agent breakdown), GET
/api/tasks/{id}, GET /api/tasks — including the 404 / 400 / 401 / 403
paths and persistence of the rows in SQLite.
"""

from __future__ import annotations

from database.models import AgentTask, DistributedTask

COMPLEX_REQUEST = (
    "research solar panels then write python code to compare prices "
    "then remind me tomorrow to buy them"
)


def _register_and_login(client, username="owner", password="Password123"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


def _guest_headers(client):
    return _register_and_login(client, "guest", "Password123")


def test_tasks_endpoints_require_auth(client):
    assert client.get("/api/tasks").status_code == 401
    assert client.get("/api/tasks/1").status_code == 401
    assert client.post("/api/tasks/distribute", json={"request": "hi"}).status_code == 401


def test_distribute_simple_request_is_one_subtask_one_agent(client, db_session):
    """The simple-request rule, through HTTP: exactly 1 subtask, 1 agent."""
    headers = _owner_headers(client)
    response = client.post(
        "/api/tasks/distribute",
        json={"request": "What is the capital of France?"},
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["intent"] == "question"
    assert body["status"] == "done"
    assert body["progress"] == {"total": 1, "done": 1, "failed": 0, "percent": 100}
    assert len(body["subtasks"]) == 1
    subtask = body["subtasks"][0]
    assert subtask["agent_name"] == "ORION"
    assert subtask["title"] == "What is the capital of France?"
    assert subtask["status"] == "done"
    assert subtask["depends_on"] == []
    assert subtask["step_index"] == 0
    assert subtask["attempts"] == 1
    assert "Paris" in subtask["result"]
    assert "Paris" in body["combined_answer"]
    assert body["subtasks"][0]["distributed_task_id"] == body["id"]

    # The rows persist in SQLite: one distributed-task row + one
    # subtask row linked to it.
    stored = db_session.query(DistributedTask).filter_by(id=body["id"]).one()
    assert stored.request == "What is the capital of France?"
    assert stored.status == "done"
    rows = db_session.query(AgentTask).filter_by(distributed_task_id=body["id"]).all()
    assert len(rows) == 1
    assert rows[0].agent_name == "ORION"
    assert rows[0].status == "done"


def test_distribute_complex_request(client, db_session):
    """A multi-part request: multiple subtasks, dependencies respected,
    combined answer present, per-agent breakdown shown."""
    headers = _owner_headers(client)
    response = client.post(
        "/api/tasks/distribute", json={"request": COMPLEX_REQUEST}, headers=headers
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "done"
    assert body["progress"] == {"total": 3, "done": 3, "failed": 0, "percent": 100}
    assert [s["agent_name"] for s in body["subtasks"]] == ["ORION", "NEXUS", "CHRONOS"]
    assert [s["depends_on"] for s in body["subtasks"]] == [[], [0], [1]]
    assert [s["step_index"] for s in body["subtasks"]] == [0, 1, 2]
    assert all(s["status"] == "done" for s in body["subtasks"])
    # Combined answer contains every subtask result + its agent.
    for subtask in body["subtasks"]:
        assert subtask["result"] in body["combined_answer"]
        assert f"[{subtask['agent_name']}]" in body["combined_answer"]
    # Persisted: 1 parent row + 3 subtask rows.
    assert db_session.query(DistributedTask).count() == 1
    assert (
        db_session.query(AgentTask)
        .filter_by(distributed_task_id=body["id"])
        .count()
        == 3
    )


def test_get_distributed_task_returns_same_data(client):
    headers = _owner_headers(client)
    created = client.post(
        "/api/tasks/distribute",
        json={"request": "What is the capital of France?"},
        headers=headers,
    )
    assert created.status_code == 200
    task_id = created.json()["id"]
    fetched = client.get(f"/api/tasks/{task_id}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json() == created.json()


def test_list_distributed_tasks(client):
    headers = _owner_headers(client)
    first = client.post(
        "/api/tasks/distribute",
        json={"request": "What is the capital of France?"},
        headers=headers,
    ).json()
    second = client.post(
        "/api/tasks/distribute",
        json={"request": "research black holes"},
        headers=headers,
    ).json()
    listed = client.get("/api/tasks", headers=headers)
    assert listed.status_code == 200
    ids = [entry["id"] for entry in listed.json()]
    assert ids == [second["id"], first["id"]]  # newest first
    assert all("progress" in entry and "subtasks" in entry for entry in listed.json())
    assert listed.json()[0]["progress"]["total"] == 1


def test_get_unknown_distributed_task_is_404(client):
    headers = _owner_headers(client)
    assert client.get("/api/tasks/9999", headers=headers).status_code == 404


def test_distribute_bad_input_is_400(client):
    headers = _owner_headers(client)
    assert client.post(
        "/api/tasks/distribute", json={"request": ""}, headers=headers
    ).status_code == 400
    assert client.post(
        "/api/tasks/distribute", json={"request": "   "}, headers=headers
    ).status_code == 400
    assert client.post(
        "/api/tasks/distribute", json={}, headers=headers
    ).status_code == 400
    assert client.post(
        "/api/tasks/distribute",
        json={"request": "hi", "persona": "uniqa"},
        headers=headers,
    ).status_code == 400
    assert client.post(
        "/api/tasks/distribute",
        json={"request": "x" * 10001},
        headers=headers,
    ).status_code == 400


def test_distribute_is_owner_only(client):
    _owner_headers(client)
    guest = _guest_headers(client)
    assert client.post(
        "/api/tasks/distribute",
        json={"request": "What is the capital of France?"},
        headers=guest,
    ).status_code == 403


def test_task_reads_are_scoped_per_user(client):
    owner = _owner_headers(client)
    guest = _guest_headers(client)
    created = client.post(
        "/api/tasks/distribute",
        json={"request": "What is the capital of France?"},
        headers=owner,
    )
    task_id = created.json()["id"]
    # The guest cannot see the owner's distributed task (404, never a leak).
    assert client.get(f"/api/tasks/{task_id}", headers=guest).status_code == 404
    # …and the owner's task never appears in the guest's list.
    assert client.get("/api/tasks", headers=guest).json() == []
    # The owner still sees it.
    assert client.get(f"/api/tasks/{task_id}", headers=owner).status_code == 200


def test_distribute_with_explicit_persona(client):
    headers = _owner_headers(client)
    response = client.post(
        "/api/tasks/distribute",
        json={"request": "What is the capital of France?", "persona": "unique"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["status"] == "done"
    assert "Paris" in response.json()["combined_answer"]
