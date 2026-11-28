"""Brain recall tests (Master Plan 1, Phase 5, plan §9).

Proves the Core Brain actually receives recalled long-term memory and
recent conversation context in the provider call: with the mock
provider, the recalled memory text is echoed in the answer and the
response reports exactly which memories were recalled. New turns are
stored as short-term memory (conversation messages) automatically.
"""

from __future__ import annotations

from core_brain.brain import CoreBrain
from core_brain.providers.mock import MockProvider
from database.models import Conversation, ConversationMessage
from memory.service import MemoryService
from security.auth import register_user


def _owner_headers(client):
    client.post("/api/auth/register", json={"username": "owner", "password": "Password123"})
    login = client.post("/api/auth/login", json={"username": "owner", "password": "Password123"})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def test_brain_chat_passes_recalled_memory_to_provider(db_session):
    user = register_user(db_session, "owner", "Password123")
    svc = MemoryService(db_session, user.id)
    row = svc.create_memory(
        content="The user likes Urdu poetry, especially Iqbal.",
        kind="learning",
        persona="shared",
        title="Poetry taste",
    )
    recalled = svc.recall_long_term("Iqbal poetry", persona="unica")
    assert [r.id for r in recalled] == [row.id]

    brain = CoreBrain(providers=[MockProvider()], sleep_fn=lambda *_: None)
    memory_context = "\n".join(
        f"- [{r.kind}] {(r.title + ': ') if r.title else ''}{r.content}"
        for r in recalled
    )
    result = brain.chat(
        "Tell me about Iqbal",
        persona="unica",
        memory_context=memory_context,
        recalled_memories=[{"id": row.id, "content": row.content}],
    )
    # The mock echoes the recalled context it was given — proof the
    # memory reached the provider call.
    assert "Recalled context used" in result.answer
    assert "Iqbal" in result.answer
    assert result.recalled_memories == [{"id": row.id, "content": row.content}]


def test_brain_chat_without_memory_has_no_recall():
    brain = CoreBrain(providers=[MockProvider()], sleep_fn=lambda *_: None)
    result = brain.chat("hello", persona="unica")
    assert result.recalled_memories == []
    assert result.recent_turns == 0
    assert "Recalled context used" not in result.answer


def test_brain_chat_api_recalls_stored_memory_and_reports_it(client, db_session):
    headers = _owner_headers(client)
    created = client.post(
        "/api/memory",
        json={
            "content": "The user likes Urdu poetry, especially Iqbal.",
            "kind": "learning",
            "persona": "shared",
            "title": "Poetry taste",
        },
        headers=headers,
    )
    assert created.status_code == 201
    memory_id = created.json()["id"]

    chat = client.post(
        "/api/brain/chat",
        json={"message": "Tell me about Iqbal and Urdu poetry"},
        headers=headers,
    )
    assert chat.status_code == 200
    body = chat.json()
    assert [m["id"] for m in body["recalled_memories"]] == [memory_id]
    assert "Iqbal" in body["answer"]
    assert "Recalled context used" in body["answer"]

    # The turn was stored as short-term memory (messages) automatically.
    conversation_id = body["conversation_id"]
    messages = (
        db_session.query(ConversationMessage)
        .filter_by(conversation_id=conversation_id)
        .order_by(ConversationMessage.id)
        .all()
    )
    assert [m.role for m in messages] == ["user", "assistant"]
    assert "Iqbal" in messages[0].content

    # A second turn in the same conversation gets the first turn back as
    # recent context (recent_turns >= 1) and still recalls the memory.
    second = client.post(
        "/api/brain/chat",
        json={"message": "More Iqbal poetry please", "conversation_id": conversation_id},
        headers=headers,
    )
    assert second.status_code == 200
    assert second.json()["recent_turns"] >= 1
    assert [m["id"] for m in second.json()["recalled_memories"]] == [memory_id]


def test_brain_chat_api_recalls_nothing_unrelated(client):
    headers = _owner_headers(client)
    created = client.post(
        "/api/memory",
        json={"content": "The user likes mangoes.", "kind": "fact", "persona": "shared"},
        headers=headers,
    )
    assert created.status_code == 201
    chat = client.post(
        "/api/brain/chat",
        json={"message": "What is the capital of France?"},
        headers=headers,
    )
    assert chat.status_code == 200
    assert chat.json()["recalled_memories"] == []
    assert "Paris" in chat.json()["answer"]
