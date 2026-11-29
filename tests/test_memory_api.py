"""Memory API tests (Master Plan 1, Phase 5, plan §9).

Covers every /api/memory/* endpoint: owner auth (401 without a token,
403 for a non-owner account), create/search/edit/delete with 201/200 and
404/400 paths, conversation history, preferences, project notes, agent
task history, export and import round-trip.
"""

from __future__ import annotations

from database.models import AgentTask, Conversation, ConversationMessage, Memory, Project


def _owner_headers(client):
    client.post("/api/auth/register", json={"username": "owner", "password": "Password123"})
    login = client.post("/api/auth/login", json={"username": "owner", "password": "Password123"})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _guest_headers(client):
    client.post("/api/auth/register", json={"username": "guest", "password": "GuestPass123"})
    login = client.post("/api/auth/login", json={"username": "guest", "password": "GuestPass123"})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _create_memory(client, headers, **overrides):
    body = {
        "content": "The user likes Urdu poetry, especially Iqbal.",
        "kind": "learning",
        "persona": "shared",
        "title": "Poetry taste",
    }
    body.update(overrides)
    return client.post("/api/memory", json=body, headers=headers)


def test_memory_endpoints_require_auth(client):
    assert client.get("/api/memory").status_code == 401
    assert client.post("/api/memory", json={"content": "x"}).status_code == 401
    assert client.get("/api/memory/search?q=x").status_code == 401
    assert client.get("/api/memory/conversations").status_code == 401
    assert client.get("/api/memory/export").status_code == 401
    assert client.get("/api/memory/backup").status_code == 401
    assert client.post("/api/memory/import", json={"data": {}}).status_code == 401


def test_memory_endpoints_forbid_non_owner(client):
    _owner_headers(client)
    guest = _guest_headers(client)
    assert client.get("/api/memory", headers=guest).status_code == 403
    assert client.post("/api/memory", json={"content": "x"}, headers=guest).status_code == 403
    assert client.get("/api/memory/search?q=x", headers=guest).status_code == 403
    assert client.get("/api/memory/export", headers=guest).status_code == 403


def test_create_search_edit_delete_memory_round_trip(client):
    headers = _owner_headers(client)
    created = _create_memory(client, headers)
    assert created.status_code == 201
    memory_id = created.json()["id"]
    assert created.json()["kind"] == "learning"

    found = client.get("/api/memory/search", params={"q": "Iqbal"}, headers=headers)
    assert found.status_code == 200
    assert [m["id"] for m in found.json()["memories"]] == [memory_id]

    edited = client.patch(
        f"/api/memory/{memory_id}",
        json={"content": "The user likes Urdu poetry, especially Faiz."},
        headers=headers,
    )
    assert edited.status_code == 200
    assert "Faiz" in edited.json()["content"]
    assert "Iqbal" not in edited.json()["content"]

    old_search = client.get("/api/memory/search", params={"q": "Iqbal"}, headers=headers)
    assert old_search.json()["memories"] == []
    new_search = client.get("/api/memory/search", params={"q": "Faiz"}, headers=headers)
    assert [m["id"] for m in new_search.json()["memories"]] == [memory_id]

    # Phase 13: deleting a memory needs an explicit confirmation.
    deleted = client.delete(
        f"/api/memory/{memory_id}", params={"confirm": "true"}, headers=headers
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] == memory_id
    gone = client.get("/api/memory/search", params={"q": "Faiz"}, headers=headers)
    assert gone.json()["memories"] == []
    assert client.delete(
        f"/api/memory/{memory_id}", params={"confirm": "true"}, headers=headers
    ).status_code == 404


def test_create_memory_bad_input_is_400(client):
    headers = _owner_headers(client)
    assert _create_memory(client, headers, kind="wrong").status_code == 400
    assert _create_memory(client, headers, persona="uniqa").status_code == 400
    assert _create_memory(client, headers, kind="short_term").status_code == 400
    assert client.post("/api/memory", json={"content": "   "}, headers=headers).status_code == 400
    assert client.post("/api/memory", json={}, headers=headers).status_code == 422


def test_update_unknown_memory_is_404_and_bad_kind_is_400(client):
    headers = _owner_headers(client)
    assert client.patch("/api/memory/9999", json={"content": "x"}, headers=headers).status_code == 404
    created = _create_memory(client, headers)
    memory_id = created.json()["id"]
    assert client.patch(f"/api/memory/{memory_id}", json={"kind": "nope"}, headers=headers).status_code == 400


def test_search_requires_query(client):
    headers = _owner_headers(client)
    assert client.get("/api/memory/search", headers=headers).status_code == 400
    assert client.get("/api/memory/search", params={"q": "  "}, headers=headers).status_code == 400


def test_list_memories_scoping(client):
    headers = _owner_headers(client)
    _create_memory(client, headers, content="shared mango note", persona="shared", title="A")
    _create_memory(client, headers, content="unica mango note", persona="unica", title="B")
    _create_memory(client, headers, content="unique mango note", persona="unique", title="C")
    assert len(client.get("/api/memory", headers=headers).json()) == 3
    assert len(client.get("/api/memory", params={"persona": "unica"}, headers=headers).json()) == 2
    assert len(client.get("/api/memory", params={"kind": "learning"}, headers=headers).json()) == 3


def test_conversation_history_endpoints(client):
    headers = _owner_headers(client)
    chat = client.post("/api/brain/chat", json={"message": "hello"}, headers=headers)
    assert chat.status_code == 200
    conversation_id = chat.json()["conversation_id"]

    listing = client.get("/api/memory/conversations", headers=headers)
    assert listing.status_code == 200
    assert len(listing.json()) == 1
    assert listing.json()[0]["id"] == conversation_id
    assert listing.json()[0]["message_count"] == 2

    detail = client.get(f"/api/memory/conversations/{conversation_id}", headers=headers)
    assert detail.status_code == 200
    assert [m["role"] for m in detail.json()["messages"]] == ["user", "assistant"]
    assert client.get("/api/memory/conversations/9999", headers=headers).status_code == 404


def test_preferences_endpoints(client):
    headers = _owner_headers(client)
    assert client.get("/api/memory/preferences", headers=headers).json() == []
    put = client.put(
        "/api/memory/preferences/theme",
        json={"value": "dark-navy"},
        headers=headers,
    )
    assert put.status_code == 200
    assert put.json() == {"key": "theme", "value": "dark-navy"}
    prefs = client.get("/api/memory/preferences", headers=headers).json()
    assert prefs == [{"key": "theme", "value": "dark-navy"}]


def test_project_notes_endpoints(client, db_session):
    headers = _owner_headers(client)
    project = Project(user_id=1, name="Garden", description="Mango garden")
    db_session.add(project)
    db_session.commit()
    created = client.post(
        f"/api/memory/projects/{project.id}/notes",
        json={"content": "Plant mangoes in March.", "title": "Plan"},
        headers=headers,
    )
    assert created.status_code == 201
    assert created.json()["project_id"] == project.id
    notes = client.get(f"/api/memory/projects/{project.id}/notes", headers=headers)
    assert len(notes.json()) == 1
    assert client.get("/api/memory/projects/9999/notes", headers=headers).status_code == 404
    assert client.post(
        "/api/memory/projects/9999/notes",
        json={"content": "x"},
        headers=headers,
    ).status_code == 404


def test_agent_tasks_endpoint_filters(client, db_session):
    headers = _owner_headers(client)
    db_session.add_all(
        [
            AgentTask(user_id=1, agent_name="ORION", title="Research mangoes", status="done"),
            AgentTask(user_id=1, agent_name="NOVA", title="Search news", status="pending"),
        ]
    )
    db_session.commit()
    all_tasks = client.get("/api/memory/agent-tasks", headers=headers)
    assert len(all_tasks.json()) == 2
    orion = client.get("/api/memory/agent-tasks", params={"agent": "orion"}, headers=headers)
    assert len(orion.json()) == 1
    done = client.get("/api/memory/agent-tasks", params={"status": "done"}, headers=headers)
    assert len(done.json()) == 1


def test_export_import_round_trip_via_api(client):
    headers = _owner_headers(client)
    created = _create_memory(client, headers)
    memory_id = created.json()["id"]

    export = client.get("/api/memory/export", headers=headers)
    assert export.status_code == 200
    assert export.json()["format"] == "unique-ai-memory-export"
    assert any(m["id"] == memory_id for m in export.json()["memories"])

    backup = client.get("/api/memory/backup", headers=headers)
    assert backup.status_code == 200
    assert backup.json()["format"] == "unique-ai-memory-backup"
    assert backup.json()["encrypted"] is True  # conftest sets a Fernet key

    assert client.delete(
        f"/api/memory/{memory_id}", params={"confirm": "true"}, headers=headers
    ).status_code == 200
    assert client.get("/api/memory/search", params={"q": "Iqbal"}, headers=headers).json()["memories"] == []

    imported = client.post(
        "/api/memory/import",
        json={"mode": "merge", "data": export.json()},
        headers=headers,
    )
    assert imported.status_code == 200
    assert imported.json()["counts"]["memories"]["imported"] == 1
    back = client.get("/api/memory/search", params={"q": "Iqbal"}, headers=headers)
    assert len(back.json()["memories"]) == 1

    # Importing the same export again merges without duplicating.
    again = client.post(
        "/api/memory/import",
        json={"mode": "merge", "backup": backup.json()},
        headers=headers,
    )
    assert again.status_code == 200
    assert again.json()["counts"]["memories"]["imported"] == 0
    assert again.json()["counts"]["memories"]["skipped"] >= 1


def test_import_bad_input_is_400(client):
    headers = _owner_headers(client)
    assert client.post("/api/memory/import", json={"mode": "merge"}, headers=headers).status_code == 400
    assert client.post(
        "/api/memory/import",
        json={"mode": "merge", "data": {"format": "nope"}},
        headers=headers,
    ).status_code == 400
    assert client.post(
        "/api/memory/import",
        json={"mode": "overwrite", "data": {"format": "unique-ai-memory-export", "version": 1}},
        headers=headers,
    ).status_code == 400
