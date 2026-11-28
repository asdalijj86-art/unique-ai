"""Persona API tests (Master Plan 1, Phase 4, plan §2).

Covers: GET /api/personas + /api/personas/current, owner-only switch
that persists across requests, unknown names rejected, non-owner switch
forbidden, and — the lossless-switch guarantee — a conversation created
as UNICA (with its messages and agent-task rows) is still fully
retrievable after switching to UNIQUE and back, and chat answers carry
the active persona.
"""

from __future__ import annotations

from database.models import AgentTask, Conversation, ConversationMessage


def _register_and_login(client, username="owner", password="Password123"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


def _second_user_headers(client):
    return _register_and_login(client, "guest", "Password123")


def test_personas_requires_auth(client):
    assert client.get("/api/personas").status_code == 401
    assert client.get("/api/personas/current").status_code == 401
    assert client.post("/api/personas/switch", json={"persona": "unique"}).status_code == 401


def test_list_personas_default_is_unica(client):
    headers = _owner_headers(client)
    response = client.get("/api/personas", headers=headers)
    assert response.status_code == 200
    personas = response.json()
    assert [p["name"] for p in personas] == ["unica", "unique"]
    by_name = {p["name"]: p for p in personas}
    unica = by_name["unica"]
    assert unica["display_name"] == "UNICA"
    assert unica["gender"] == "female"
    assert unica["is_default"] is True
    assert unica["is_active"] is True
    assert set(unica["languages"]) == {"Urdu", "English", "Roman Urdu"}
    assert unica["shared_memory"] is True
    assert unica["coordinated_agents"] == [
        "ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS",
    ]
    # Voice config present, distinct, and honestly marked not-yet-wired.
    assert unica["voice"]["gender"] == "female"
    assert unica["voice"]["voice_id"]
    assert unica["voice"]["status"] == "defined-not-wired"
    assert unica["voice"]["implemented_in_phase"] == 11
    unique = by_name["unique"]
    assert unique["display_name"] == "UNIQUE"
    assert unique["gender"] == "male"
    assert unique["is_default"] is False
    assert unique["is_active"] is False
    assert unique["voice"]["voice_id"] != unica["voice"]["voice_id"]


def test_current_persona_default_is_unica(client):
    headers = _owner_headers(client)
    response = client.get("/api/personas/current", headers=headers)
    assert response.status_code == 200
    assert response.json()["name"] == "unica"
    assert response.json()["is_active"] is True


def test_switch_persists_across_requests(client):
    headers = _owner_headers(client)
    response = client.post("/api/personas/switch", json={"persona": "unique"}, headers=headers)
    assert response.status_code == 200
    assert response.json()["active_persona"] == "unique"
    assert response.json()["display_name"] == "UNIQUE"
    assert response.json()["previous_persona"] == "unica"

    # Persists: a fresh GET sees UNIQUE as active.
    current = client.get("/api/personas/current", headers=headers)
    assert current.json()["name"] == "unique"
    listed = {p["name"]: p for p in client.get("/api/personas", headers=headers).json()}
    assert listed["unique"]["is_active"] is True
    assert listed["unica"]["is_active"] is False

    # Switch back.
    back = client.post("/api/personas/switch", json={"persona": "UNICA"}, headers=headers)
    assert back.status_code == 200
    assert back.json()["active_persona"] == "unica"
    assert client.get("/api/personas/current", headers=headers).json()["name"] == "unica"


def test_switch_unknown_persona_is_400(client):
    headers = _owner_headers(client)
    response = client.post("/api/personas/switch", json={"persona": "someone-else"}, headers=headers)
    assert response.status_code == 400
    # Active persona is unchanged after a rejected switch.
    assert client.get("/api/personas/current", headers=headers).json()["name"] == "unica"


def test_switch_forbidden_for_non_owner(client):
    _owner_headers(client)
    guest = _second_user_headers(client)
    response = client.post("/api/personas/switch", json={"persona": "unique"}, headers=guest)
    assert response.status_code == 403
    # The owner's active persona is untouched by the guest's attempt.
    assert client.get("/api/personas/current", headers=_owner_headers(client)).json()["name"] == "unica"


def test_chat_without_persona_uses_active_persona(client):
    headers = _owner_headers(client)
    first = client.post("/api/brain/chat", json={"message": "hello"}, headers=headers)
    assert first.status_code == 200
    assert first.json()["persona"] == "unica"

    client.post("/api/personas/switch", json={"persona": "unique"}, headers=headers)
    second = client.post("/api/brain/chat", json={"message": "hello"}, headers=headers)
    assert second.status_code == 200
    assert second.json()["persona"] == "unique"

    # An explicit persona parameter overrides the active one.
    third = client.post(
        "/api/brain/chat", json={"message": "hello", "persona": "unica"}, headers=headers
    )
    assert third.status_code == 200
    assert third.json()["persona"] == "unica"
    # ...and the active persona is still UNIQUE afterwards.
    assert client.get("/api/personas/current", headers=headers).json()["name"] == "unique"


def test_chat_records_answering_persona_on_conversation(client, db_session):
    headers = _owner_headers(client)
    client.post("/api/personas/switch", json={"persona": "unique"}, headers=headers)
    response = client.post("/api/brain/chat", json={"message": "hello"}, headers=headers)
    assert response.status_code == 200
    conversation = db_session.query(Conversation).filter_by(id=response.json()["conversation_id"]).one()
    assert conversation.persona == "unique"


def test_switch_is_lossless(client, db_session):
    """Switching personas loses nothing: the UNICA conversation, its
    messages and its agent-task rows all survive a switch to UNIQUE
    and back, and the conversation is still usable afterwards."""
    headers = _owner_headers(client)

    # 1. Chat as UNICA (default): creates a conversation + 2 messages + 1 task.
    first = client.post(
        "/api/brain/chat",
        json={"message": "research solar panels then compare prices then write a summary"},
        headers=headers,
    )
    assert first.status_code == 200
    assert first.json()["persona"] == "unica"
    conversation_id = first.json()["conversation_id"]
    assert len(first.json()["subtasks"]) == 3

    # 2. Switch to UNIQUE, chat there (new conversation, new tasks).
    client.post("/api/personas/switch", json={"persona": "unique"}, headers=headers)
    second = client.post("/api/brain/chat", json={"message": "hello"}, headers=headers)
    assert second.status_code == 200
    assert second.json()["persona"] == "unique"
    assert second.json()["conversation_id"] != conversation_id

    # 3. Switch back to UNICA.
    client.post("/api/personas/switch", json={"persona": "unica"}, headers=headers)
    assert client.get("/api/personas/current", headers=headers).json()["name"] == "unica"

    # 4. Everything from step 1 is still present, untouched.
    conversation = db_session.query(Conversation).filter_by(id=conversation_id).one()
    assert conversation.persona == "unica"
    assert conversation.user_id == 1
    messages = (
        db_session.query(ConversationMessage)
        .filter_by(conversation_id=conversation_id)
        .order_by(ConversationMessage.id)
        .all()
    )
    assert [m.role for m in messages] == ["user", "assistant"]
    assert messages[0].content.startswith("research solar panels")
    tasks = db_session.query(AgentTask).filter_by(user_id=1).all()
    assert len(tasks) == 4  # 3 from the UNICA turn + 1 from the UNIQUE turn
    assert sum(1 for t in tasks if t.status == "done") == 4

    # 5. The old conversation is still usable: continue it as UNICA.
    continued = client.post(
        "/api/brain/chat",
        json={"message": "and now?", "conversation_id": conversation_id},
        headers=headers,
    )
    assert continued.status_code == 200
    assert continued.json()["conversation_id"] == conversation_id
    assert continued.json()["persona"] == "unica"
    count = (
        db_session.query(ConversationMessage)
        .filter_by(conversation_id=conversation_id)
        .count()
    )
    assert count == 4  # two turns x (user + assistant)
