"""Agents API tests (Master Plan 1, Phase 6, plan §3).

Covers: GET /api/agents (roster + status + workload), GET
/api/agents/{name}, GET /api/agents/{name}/tasks, POST
/api/agents/{name}/task (owner-only create + run), POST
/api/agents/tasks/{id}/reassign (owner-only, audited) — including the
404 / 400 / 401 / 403 paths.
"""

from __future__ import annotations

from database.models import AgentTask, AuditLog


def _register_and_login(client, username="owner", password="Password123"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


def _guest_headers(client):
    return _register_and_login(client, "guest", "Password123")


def test_agents_endpoints_require_auth(client):
    assert client.get("/api/agents").status_code == 401
    assert client.get("/api/agents/nexus").status_code == 401
    assert client.get("/api/agents/nexus/tasks").status_code == 401
    assert client.post("/api/agents/nexus/task", json={"title": "hi"}).status_code == 401
    assert client.post("/api/agents/tasks/1/reassign", json={"to_agent": "ORION"}).status_code == 401


def test_list_agents_roster_with_status_and_capabilities(client):
    headers = _owner_headers(client)
    response = client.get("/api/agents", headers=headers)
    assert response.status_code == 200
    agents = response.json()
    assert [a["name"] for a in agents] == [
        "ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS",
    ]
    by_name = {a["name"]: a for a in agents}
    assert by_name["ORION"]["specialty"] == "Research"
    assert by_name["NOVA"]["specialty"] == "Web Search"
    assert by_name["PIXEL"]["specialty"] == "Social Media"
    assert by_name["ATLAS"]["specialty"] == "Files and Documents"
    assert by_name["NEXUS"]["specialty"] == "Coding and Programming"
    assert by_name["QUANTUM"]["specialty"] == "Data Analysis"
    assert by_name["CHRONOS"]["specialty"] == "Scheduling and Tasks"
    for agent in agents:
        # Equal capabilities: every agent lists all seven.
        assert agent["capabilities"] == [
            "research", "web_search", "social_media", "files_documents",
            "coding", "data_analysis", "scheduling",
        ]
        assert agent["specialty_capability"] in agent["capabilities"]
        assert agent["description"]
        assert agent["status"] == "idle"
        assert agent["open_task_count"] == 0


def test_get_one_agent_with_recent_tasks(client, db_session):
    headers = _owner_headers(client)
    response = client.get("/api/agents/nexus", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "NEXUS"
    assert body["specialty"] == "Coding and Programming"
    assert body["status"] == "idle"
    assert body["recent_tasks"] == []

    # Case-insensitive name.
    assert client.get("/api/agents/Orion", headers=headers).json()["name"] == "ORION"


def test_get_unknown_agent_is_404(client):
    headers = _owner_headers(client)
    assert client.get("/api/agents/DANIAL", headers=headers).status_code == 404
    assert client.get("/api/agents/nope", headers=headers).status_code == 404
    assert client.get("/api/agents/nope/tasks", headers=headers).status_code == 404


def test_create_task_runs_and_persists(client, db_session):
    headers = _owner_headers(client)
    response = client.post(
        "/api/agents/nexus/task",
        json={"title": "What is the capital of France?"},
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["agent_name"] == "NEXUS"
    assert body["title"] == "What is the capital of France?"
    assert body["status"] == "done"
    assert "Paris" in body["result"]
    assert body["capability"] == "coding"  # NEXUS specialty by default

    row = db_session.query(AgentTask).filter_by(id=body["id"]).one()
    assert row.agent_name == "NEXUS"
    assert row.status == "done"
    assert row.user_id == 1

    # The roster now shows NEXUS idle again (the run finished), and the
    # task history shows the run.
    listed = {a["name"]: a for a in client.get("/api/agents", headers=headers).json()}
    assert listed["NEXUS"]["open_task_count"] == 0
    history = client.get("/api/agents/nexus/tasks", headers=headers)
    assert history.status_code == 200
    assert len(history.json()) == 1
    assert history.json()[0]["id"] == body["id"]
    assert history.json()[0]["status"] == "done"
    # The single-agent view also carries it as a recent task.
    detail = client.get("/api/agents/nexus", headers=headers).json()
    assert [t["id"] for t in detail["recent_tasks"]] == [body["id"]]


def test_create_task_any_capability_under_any_agent(client, db_session):
    """Equal capabilities through the API: NEXUS runs a scheduling task,
    PIXEL runs a research task — both finish."""
    headers = _owner_headers(client)
    first = client.post(
        "/api/agents/nexus/task",
        json={"title": "remind me at 6pm to call mum", "capability": "scheduling"},
        headers=headers,
    )
    assert first.status_code == 200
    assert first.json()["agent_name"] == "NEXUS"
    assert first.json()["capability"] == "scheduling"
    assert first.json()["status"] == "done"
    second = client.post(
        "/api/agents/pixel/task",
        json={"title": "research black holes", "capability": "research"},
        headers=headers,
    )
    assert second.status_code == 200
    assert second.json()["agent_name"] == "PIXEL"
    assert second.json()["status"] == "done"


def test_create_task_bad_input(client):
    headers = _owner_headers(client)
    assert client.post(
        "/api/agents/nexus/task", json={"title": ""}, headers=headers
    ).status_code == 400
    assert client.post(
        "/api/agents/nexus/task", json={}, headers=headers
    ).status_code == 400
    assert client.post(
        "/api/agents/nexus/task",
        json={"title": "hi", "capability": "teleport"},
        headers=headers,
    ).status_code == 400
    assert client.post(
        "/api/agents/nexus/task",
        json={"title": "hi", "persona": "uniqa"},
        headers=headers,
    ).status_code == 400


def test_create_task_unknown_agent_is_404(client):
    headers = _owner_headers(client)
    response = client.post(
        "/api/agents/danial/task", json={"title": "hi"}, headers=headers
    )
    assert response.status_code == 404


def test_create_task_owner_only(client):
    _owner_headers(client)
    guest = _guest_headers(client)
    response = client.post(
        "/api/agents/nexus/task", json={"title": "hi"}, headers=guest
    )
    assert response.status_code == 403


def test_reassign_moves_task_between_agents(client, db_session):
    headers = _owner_headers(client)
    created = client.post(
        "/api/agents/nexus/task",
        json={"title": "write python code to sort a list", "detail": "standard library only"},
        headers=headers,
    )
    assert created.status_code == 200
    task_id = created.json()["id"]
    assert created.json()["status"] == "done"

    moved = client.post(
        f"/api/agents/tasks/{task_id}/reassign",
        json={"to_agent": "orion"},
        headers=headers,
    )
    assert moved.status_code == 200
    body = moved.json()
    assert body["id"] == task_id
    assert body["agent_name"] == "ORION"
    assert body["status"] == "reassigned"
    assert "reassigned_from=NEXUS" in body["payload"]
    assert "standard library only" in body["payload"]

    # The row moved in the database, and the audit log records it.
    row = db_session.query(AgentTask).filter_by(id=task_id).one()
    assert row.agent_name == "ORION"
    assert row.status == "reassigned"
    audits = db_session.query(AuditLog).filter_by(event="agent.task_reassign").all()
    assert len(audits) == 1
    assert "NEXUS to ORION" in audits[0].detail

    # History follows the move.
    assert client.get("/api/agents/orion/tasks", headers=headers).json()[0]["id"] == task_id
    assert client.get("/api/agents/nexus/tasks", headers=headers).json() == []
    # ORION now owes the work: workload 1, status working.
    listed = {a["name"]: a for a in client.get("/api/agents", headers=headers).json()}
    assert listed["ORION"]["open_task_count"] == 1
    assert listed["ORION"]["status"] == "working"
    assert listed["NEXUS"]["open_task_count"] == 0


def test_reassign_bad_input(client):
    headers = _owner_headers(client)
    created = client.post(
        "/api/agents/nexus/task", json={"title": "hello"}, headers=headers
    )
    task_id = created.json()["id"]
    # Unknown task → 404.
    assert client.post(
        "/api/agents/tasks/9999/reassign", json={"to_agent": "ORION"}, headers=headers
    ).status_code == 404
    # Unknown agent → 400.
    assert client.post(
        f"/api/agents/tasks/{task_id}/reassign", json={"to_agent": "DANIAL"}, headers=headers
    ).status_code == 400
    # Same agent → 400.
    assert client.post(
        f"/api/agents/tasks/{task_id}/reassign", json={"to_agent": "NEXUS"}, headers=headers
    ).status_code == 400
    # Empty target → 400.
    assert client.post(
        f"/api/agents/tasks/{task_id}/reassign", json={"to_agent": ""}, headers=headers
    ).status_code == 400


def test_reassign_owner_only_and_history_is_scoped_per_user(client):
    headers = _owner_headers(client)
    guest = _guest_headers(client)
    created = client.post(
        "/api/agents/nexus/task", json={"title": "hello"}, headers=headers
    )
    task_id = created.json()["id"]
    # Non-owner cannot reassign at all.
    assert client.post(
        f"/api/agents/tasks/{task_id}/reassign",
        json={"to_agent": "ORION"},
        headers=guest,
    ).status_code == 403
    # …and the owner's task never appears in the guest's history
    # (history is scoped to the caller).
    assert client.get("/api/agents/nexus/tasks", headers=guest).json() == []


def test_agent_task_history_filters_by_status(client):
    headers = _owner_headers(client)
    client.post("/api/agents/orion/task", json={"title": "research black holes"}, headers=headers)
    client.post("/api/agents/orion/task", json={"title": "research solar panels"}, headers=headers)
    all_tasks = client.get("/api/agents/orion/tasks", headers=headers)
    assert len(all_tasks.json()) == 2
    done = client.get("/api/agents/orion/tasks?status=done", headers=headers)
    assert len(done.json()) == 2
    failed = client.get("/api/agents/orion/tasks?status=failed", headers=headers)
    assert failed.json() == []
    bad = client.get("/api/agents/orion/tasks?status=bogus", headers=headers)
    assert bad.status_code == 400


def test_roster_shows_working_agent_with_open_task(client, db_session):
    """An open (pending) row — as the Phase 7 engine would leave one —
    shows as working with a workload of 1 on the roster."""
    headers = _owner_headers(client)
    db_session.add(AgentTask(
        user_id=1, agent_name="CHRONOS", title="queued reminder",
        status="pending", payload="capability=scheduling", result="",
    ))
    db_session.commit()
    listed = {a["name"]: a for a in client.get("/api/agents", headers=headers).json()}
    assert listed["CHRONOS"]["status"] == "working"
    assert listed["CHRONOS"]["open_task_count"] == 1
    assert listed["ORION"]["status"] == "idle"
