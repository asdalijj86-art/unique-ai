"""Brain API tests (Master Plan 1, Phase 3).

Covers: /api/brain/chat requires auth, returns the answer + plan +
subtasks with the mock provider, persists the conversation + both
messages + agent-task rows, continues an existing conversation, and
/api/brain/providers lists providers without leaking any key.
"""

from __future__ import annotations

import pytest

from database.models import AgentTask, Conversation, ConversationMessage


def _auth_headers(client):
    client.post(
        "/api/auth/register",
        json={"username": "owner", "password": "Password123"},
    )
    login = client.post(
        "/api/auth/login", json={"username": "owner", "password": "Password123"}
    )
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def test_brain_chat_requires_auth(client):
    response = client.post("/api/brain/chat", json={"message": "hello"})
    assert response.status_code == 401


def test_brain_providers_requires_auth(client):
    assert client.get("/api/brain/providers").status_code == 401


def test_brain_chat_with_mock_persists_everything(client, db_session):
    headers = _auth_headers(client)
    response = client.post(
        "/api/brain/chat",
        json={"message": "What is the capital of France?"},
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert "Paris" in body["answer"]
    assert body["intent"] == "question"
    assert body["provider"] == "mock"
    assert body["persona"] == "unica"
    assert body["plan"]["intent"] == "question"
    assert len(body["plan"]["steps"]) == 1
    assert len(body["subtasks"]) == 1
    assert body["subtasks"][0]["agent_name"] == "ORION"
    assert body["subtasks"][0]["status"] == "done"

    conversation_id = body["conversation_id"]
    conversation = db_session.query(Conversation).filter_by(id=conversation_id).one()
    assert conversation.user_id == 1
    messages = (
        db_session.query(ConversationMessage)
        .filter_by(conversation_id=conversation_id)
        .order_by(ConversationMessage.id)
        .all()
    )
    assert [m.role for m in messages] == ["user", "assistant"]
    assert messages[0].content == "What is the capital of France?"
    assert "Paris" in messages[1].content
    tasks = db_session.query(AgentTask).filter_by(user_id=1).all()
    assert len(tasks) == 1
    assert tasks[0].agent_name == "ORION"
    assert tasks[0].status == "done"


def test_brain_chat_continues_conversation(client, db_session):
    headers = _auth_headers(client)
    first = client.post("/api/brain/chat", json={"message": "hello"}, headers=headers)
    assert first.status_code == 200
    conversation_id = first.json()["conversation_id"]
    second = client.post(
        "/api/brain/chat",
        json={"message": "What is the capital of France?", "conversation_id": conversation_id},
        headers=headers,
    )
    assert second.status_code == 200
    assert second.json()["conversation_id"] == conversation_id
    count = (
        db_session.query(ConversationMessage)
        .filter_by(conversation_id=conversation_id)
        .count()
    )
    assert count == 4  # two turns x (user + assistant)


def test_brain_chat_unknown_conversation_is_404(client):
    headers = _auth_headers(client)
    response = client.post(
        "/api/brain/chat",
        json={"message": "hello", "conversation_id": 9999},
        headers=headers,
    )
    assert response.status_code == 404


def test_brain_chat_bad_persona_is_400(client):
    headers = _auth_headers(client)
    response = client.post(
        "/api/brain/chat",
        json={"message": "hello", "persona": "someone-else"},
        headers=headers,
    )
    assert response.status_code == 400


def test_brain_chat_multi_step_plan_creates_subtasks(client, db_session):
    headers = _auth_headers(client)
    response = client.post(
        "/api/brain/chat",
        json={"message": "research solar panels then compare prices then write a summary"},
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert len(body["subtasks"]) == 3
    assert body["plan"]["steps"][2]["depends_on"] == [1]
    assert db_session.query(AgentTask).count() == 3


def test_brain_providers_lists_active_without_key(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "SECRET-KEY-VALUE-12345")
    monkeypatch.delenv("UNIQUE_AI_PROVIDER", raising=False)
    headers = _auth_headers(client)
    response = client.get("/api/brain/providers", headers=headers)
    assert response.status_code == 200
    assert "SECRET-KEY-VALUE-12345" not in response.text
    by_name = {entry["name"]: entry for entry in response.json()}
    assert set(by_name) == {"mock", "gemini"}
    assert by_name["mock"]["active"] is True
    assert by_name["gemini"]["active"] is False
    assert by_name["gemini"]["configured"] is True
    assert by_name["gemini"]["vision"] is True
    assert by_name["mock"]["vision"] is False
