"""Memory integrity tests (security audit fix, Defect 1).

Spec checks covered here: (11) search/retrieval work normally,
(12) AI chat memory access intact, (13) users' memories isolated
from each other, (14) no memory content in logs, (15) backup/restore
keeps memory readable with the correct key.
"""

from __future__ import annotations

import logging

import pytest
from sqlalchemy import text

from database.models import Memory
from memory.service import MemoryService, export_memory, import_memory, make_backup
from security.auth import register_user

MARKER = "ZebraQuixoticMango-7741"


def _owner_headers(client, username="owner"):
    client.post("/api/auth/register", json={"username": username, "password": "Password123"})
    login = client.post("/api/auth/login", json={"username": username, "password": "Password123"})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def test_search_and_retrieval_work_normally(db_session):
    user = register_user(db_session, "owner", "Password123")
    svc = MemoryService(db_session, user.id)
    title_hit = svc.create_memory(
        content="something unrelated", title="Mango season", persona="shared"
    )
    content_hit = svc.create_memory(
        content="The user buys mangoes every week.", persona="shared"
    )
    svc.create_memory(content="The user likes Iqbal.", persona="shared")
    # Ranking is unchanged: title hit (3) beats content hit (1).
    result = svc.search("mangoes")
    assert [m["id"] for m in result["memories"]] == [title_hit.id, content_hit.id]
    assert result["memories"][0]["content"] == "something unrelated"
    assert result["memories"][1]["content"] == "The user buys mangoes every week."
    recalled = svc.recall_long_term("mangoes", persona="unica")
    assert {r.id for r in recalled} == {title_hit.id, content_hit.id}
    listed = svc.list_memories()
    assert {m.content for m in listed} == {
        "something unrelated",
        "The user buys mangoes every week.",
        "The user likes Iqbal.",
    }


def test_ai_chat_memory_access_intact(client):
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
    assert created.status_code == 201, created.text
    chat = client.post(
        "/api/brain/chat", json={"message": "Tell me about Iqbal"}, headers=headers
    )
    assert chat.status_code == 200, chat.text
    body = chat.json()
    # The mock provider echoes the recalled context — proof the
    # encrypted memory reached the brain in plaintext.
    assert "Iqbal" in body["answer"]
    assert body["recalled_memories"], "chat should recall the stored memory"
    assert body["recalled_memories"][0]["content"] == (
        "The user likes Urdu poetry, especially Iqbal."
    )


def test_users_memories_isolated_from_each_other(db_session):
    owner = register_user(db_session, "owner", "Password123")
    guest = register_user(db_session, "guest", "GuestPass123")
    owner_svc = MemoryService(db_session, owner.id)
    guest_svc = MemoryService(db_session, guest.id)
    owner_svc.create_memory(content="owner secret mango note", persona="shared")
    guest_svc.create_memory(content="guest-only stale note", persona="shared")
    assert [m.content for m in owner_svc.list_memories()] == ["owner secret mango note"]
    assert [m.content for m in guest_svc.list_memories()] == ["guest-only stale note"]
    assert owner_svc.search("mango")["memories"]
    assert guest_svc.search("mango")["memories"] == []
    assert guest_svc.search("stale")["memories"]
    assert owner_svc.search("stale")["memories"] == []
    # Even at the raw level the rows belong to different users.
    rows = db_session.execute(
        text("SELECT user_id, content FROM memories")
    ).all()
    assert len(rows) == 2
    assert {r[0] for r in rows} == {owner.id, guest.id}
    assert all("secret mango" not in (r[1] or "") for r in rows)


def test_no_memory_content_in_logs(db_session, caplog):
    user = register_user(db_session, "owner", "Password123")
    svc = MemoryService(db_session, user.id)
    with caplog.at_level(logging.DEBUG):
        svc.create_memory(content=f"My private note {MARKER}", kind="note")
        svc.search(MARKER)
        svc.recall_long_term(MARKER)
        export_memory(db_session, user.id)
        make_backup(db_session, user.id)
    assert MARKER not in caplog.text
    assert "My private note" not in caplog.text


def test_backup_restore_keeps_memory_readable_with_correct_key(db_session):
    user = register_user(db_session, "owner", "Password123")
    svc = MemoryService(db_session, user.id)
    svc.create_memory(
        content="The user likes Iqbal.", kind="learning", persona="shared", title="Poetry"
    )
    envelope = make_backup(db_session, user.id)
    assert envelope["encrypted"] is True
    # Wipe, then restore — the memory comes back readable.
    db_session.query(Memory).filter(Memory.user_id == user.id).delete()
    db_session.commit()
    assert svc.list_memories() == []
    result = import_memory(db_session, user.id, envelope, mode="merge")
    assert result["counts"]["memories"]["imported"] == 1
    restored = svc.list_memories()
    assert len(restored) == 1
    assert restored[0].content == "The user likes Iqbal."
    # …and the restored row is stored encrypted, not plaintext.
    raw = db_session.execute(
        text("SELECT content FROM memories WHERE id = :id"), {"id": restored[0].id}
    ).scalar_one()
    assert raw != "The user likes Iqbal."
    assert raw.startswith("mem-v1:")


def test_backup_restore_via_api_keeps_memory_readable(client):
    headers = _owner_headers(client)
    created = client.post(
        "/api/memory",
        json={"content": "The user likes Iqbal.", "kind": "learning", "persona": "shared", "title": "Poetry"},
        headers=headers,
    )
    assert created.status_code == 201
    envelope = client.get("/api/security/backup", headers=headers).json()
    assert envelope["encrypted"] is True
    memory_id = created.json()["id"]
    assert client.delete(
        f"/api/memory/{memory_id}", params={"confirm": "true"}, headers=headers
    ).status_code == 200
    restored = client.post(
        "/api/security/restore",
        json={"backup": envelope, "mode": "merge", "confirm": True, "backup_id": envelope["id"]},
        headers=headers,
    )
    assert restored.status_code == 200, restored.text
    found = client.get("/api/memory/search", params={"q": "Iqbal"}, headers=headers)
    assert len(found.json()["memories"]) == 1
    assert found.json()["memories"][0]["content"] == "The user likes Iqbal."
