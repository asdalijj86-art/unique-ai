"""Memory service unit tests (Master Plan 1, Phase 5, plan §9).

Covers: long-term store/recall, per-persona vs shared scoping, short-term
memory (recent conversation turns), LIKE-based ranked search over
memories + messages, edit/delete (audited), preferences, project memory,
agent task history, and export / encrypted-backup / import round-trips
(merge + replace).
"""

from __future__ import annotations

import pytest

from database.models import (
    AgentTask,
    AuditLog,
    Conversation,
    ConversationMessage,
    Memory,
    Project,
)
from memory.service import (
    MemoryNotFound,
    MemoryService,
    MemoryValidationError,
    export_memory,
    import_memory,
    make_backup,
)
from security.auth import register_user


def _make_user(db_session, username="owner", password="Password123"):
    return register_user(db_session, username, password)


def _service(db_session, user):
    return MemoryService(db_session, user.id)


def _seed_conversation(db_session, user, persona="unica", title="Chat"):
    conv = Conversation(user_id=user.id, persona=persona, title=title)
    db_session.add(conv)
    db_session.commit()
    db_session.refresh(conv)
    return conv


def _add_message(db_session, conv_id, role, content):
    msg = ConversationMessage(conversation_id=conv_id, role=role, content=content)
    db_session.add(msg)
    db_session.commit()
    return msg


# -- long-term store / recall / scoping ------------------------------------


def test_create_and_recall_long_term_memory(db_session):
    user = _make_user(db_session)
    svc = _service(db_session, user)
    row = svc.create_memory(
        content="The user likes Urdu poetry, especially Iqbal.",
        kind="learning",
        persona="shared",
        title="Poetry taste",
    )
    assert row.id is not None
    recalled = svc.recall_long_term("Urdu poetry Iqbal", persona="unica")
    assert [r.id for r in recalled] == [row.id]
    assert recalled[0].kind == "learning"


def test_recall_is_scoped_per_persona_vs_shared(db_session):
    user = _make_user(db_session)
    svc = _service(db_session, user)
    shared = svc.create_memory(content="shared fact about mangoes", persona="shared")
    unica_only = svc.create_memory(content="unica-only note about mangoes", persona="unica")
    unique_only = svc.create_memory(content="unique-only note about mangoes", persona="unique")
    # UNICA sees shared + her own, never UNIQUE's.
    seen_by_unica = {r.id for r in svc.recall_long_term("mangoes", persona="unica")}
    assert seen_by_unica == {shared.id, unica_only.id}
    # UNIQUE sees shared + his own, never UNICA's.
    seen_by_unique = {r.id for r in svc.recall_long_term("mangoes", persona="unique")}
    assert seen_by_unique == {shared.id, unique_only.id}


def test_recall_returns_empty_when_nothing_matches(db_session):
    user = _make_user(db_session)
    svc = _service(db_session, user)
    svc.create_memory(content="The user likes mangoes.", persona="shared")
    assert svc.recall_long_term("quantum physics homework", persona="unica") == []


def test_create_memory_validates_kind_persona_content(db_session):
    user = _make_user(db_session)
    svc = _service(db_session, user)
    with pytest.raises(MemoryValidationError):
        svc.create_memory(content="x", kind="wrong-kind")
    with pytest.raises(MemoryValidationError):
        svc.create_memory(content="x", persona="uniqa")
    with pytest.raises(MemoryValidationError):
        svc.create_memory(content="   ")
    # short_term is a valid stored kind at the service layer (legacy
    # Phase 2 rows) but not a creatable long-term kind.
    with pytest.raises(MemoryValidationError):
        svc.create_memory(content="x", kind="short_term")


def test_list_memories_persona_filter_includes_shared(db_session):
    user = _make_user(db_session)
    svc = _service(db_session, user)
    svc.create_memory(content="shared one", persona="shared")
    svc.create_memory(content="unica one", persona="unica")
    svc.create_memory(content="unique one", persona="unique")
    assert len(svc.list_memories(persona="unica")) == 2
    assert len(svc.list_memories(persona="unique")) == 2
    assert len(svc.list_memories()) == 3
    assert len(svc.list_memories(kind="note")) == 3


# -- short-term memory -------------------------------------------------------


def test_recent_context_is_last_turns_oldest_first(db_session):
    user = _make_user(db_session)
    svc = _service(db_session, user)
    conv = _seed_conversation(db_session, user)
    for i in range(5):
        _add_message(db_session, conv.id, "user", f"question {i}")
        _add_message(db_session, conv.id, "assistant", f"answer {i}")
    recent = svc.recent_context(conv.id, turns=2)
    assert [m.content for m in recent] == [
        "question 3", "answer 3", "question 4", "answer 4",
    ]


def test_recent_context_unknown_conversation_is_404(db_session):
    user = _make_user(db_session)
    with pytest.raises(MemoryNotFound):
        _service(db_session, user).recent_context(9999)


def test_recent_context_isolated_per_user(db_session):
    owner = _make_user(db_session, "owner")
    guest = _make_user(db_session, "guest", "GuestPass123")
    conv = _seed_conversation(db_session, owner)
    _add_message(db_session, conv.id, "user", "owner secret question")
    with pytest.raises(MemoryNotFound):
        _service(db_session, guest).recent_context(conv.id)


# -- search ------------------------------------------------------------------


def test_search_finds_memories_and_messages_ranked(db_session):
    user = _make_user(db_session)
    svc = _service(db_session, user)
    title_hit = svc.create_memory(
        content="something unrelated", title="Mango season", persona="shared"
    )
    content_hit = svc.create_memory(
        content="The user buys mangoes every week.", persona="shared"
    )
    conv = _seed_conversation(db_session, user)
    _add_message(db_session, conv.id, "user", "Do mangoes grow in Oman?")
    result = svc.search("mango", persona="unica")
    assert [m["id"] for m in result["memories"]] == [title_hit.id, content_hit.id]
    assert result["memories"][0]["score"] > result["memories"][1]["score"]
    assert len(result["messages"]) == 1
    assert result["messages"][0]["role"] == "user"


def test_search_empty_query_is_400(db_session):
    user = _make_user(db_session)
    with pytest.raises(MemoryValidationError):
        _service(db_session, user).search("  ")


def test_search_does_not_leak_other_users_memories(db_session):
    owner = _make_user(db_session, "owner")
    guest = _make_user(db_session, "guest", "GuestPass123")
    _service(db_session, owner).create_memory(
        content="owner secret mango note", persona="shared"
    )
    result = _service(db_session, guest).search("mango")
    assert result["memories"] == [] and result["messages"] == []


# -- edit / delete (audited) -------------------------------------------------


def test_update_memory_changes_only_given_fields(db_session):
    user = _make_user(db_session)
    svc = _service(db_session, user)
    row = svc.create_memory(content="old content", title="Old", kind="note")
    updated = svc.update_memory(row.id, content="new content")
    assert updated.content == "new content"
    assert updated.title == "Old" and updated.kind == "note"
    assert (
        db_session.query(AuditLog)
        .filter(AuditLog.event == "memory.update", AuditLog.user_id == user.id)
        .count()
        == 1
    )


def test_update_unknown_memory_is_404(db_session):
    user = _make_user(db_session)
    with pytest.raises(MemoryNotFound):
        _service(db_session, user).update_memory(9999, content="x")


def test_delete_memory_removes_row_and_audits(db_session):
    user = _make_user(db_session)
    svc = _service(db_session, user)
    row = svc.create_memory(content="to delete", persona="shared")
    svc.delete_memory(row.id)
    assert db_session.query(Memory).filter(Memory.id == row.id).count() == 0
    assert (
        db_session.query(AuditLog)
        .filter(AuditLog.event == "memory.delete", AuditLog.user_id == user.id)
        .count()
        == 1
    )
    with pytest.raises(MemoryNotFound):
        svc.delete_memory(row.id)


# -- conversations -----------------------------------------------------------


def test_list_and_get_conversations(db_session):
    user = _make_user(db_session)
    svc = _service(db_session, user)
    conv = _seed_conversation(db_session, user, title="Mango chat")
    _add_message(db_session, conv.id, "user", "hello mango")
    _add_message(db_session, conv.id, "assistant", "hello!")
    summaries = svc.list_conversations()
    assert len(summaries) == 1
    assert summaries[0]["message_count"] == 2
    assert summaries[0]["last_message"] == "hello!"
    detail = svc.get_conversation(conv.id)
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]
    with pytest.raises(MemoryNotFound):
        svc.get_conversation(9999)


# -- preferences -------------------------------------------------------------


def test_preferences_round_trip(db_session):
    user = _make_user(db_session)
    svc = _service(db_session, user)
    assert svc.get_preference("theme") is None
    svc.set_preference("theme", "dark-navy")
    assert svc.get_preference("theme") == "dark-navy"
    svc.set_preference("theme", "violet")
    assert svc.get_preference("theme") == "violet"
    assert {p.key for p in svc.list_preferences()} >= {"theme"}


# -- project memory + agent task history --------------------------------------


def test_project_notes_attach_to_project(db_session):
    user = _make_user(db_session)
    svc = _service(db_session, user)
    project = Project(user_id=user.id, name="Garden", description="Mango garden")
    db_session.add(project)
    db_session.commit()
    note = svc.add_project_note(project.id, "Plant mangoes in March.", title="Plan")
    assert note.project_id == project.id
    assert note.kind == "note"
    notes = svc.list_project_notes(project.id)
    assert [n.id for n in notes] == [note.id]
    with pytest.raises(MemoryNotFound):
        svc.add_project_note(9999, "nope")


def test_agent_task_history_filters(db_session):
    user = _make_user(db_session)
    svc = _service(db_session, user)
    db_session.add_all(
        [
            AgentTask(user_id=user.id, agent_name="ORION", title="Research mangoes", status="done"),
            AgentTask(user_id=user.id, agent_name="ORION", title="Research dates", status="failed"),
            AgentTask(user_id=user.id, agent_name="NOVA", title="Search news", status="done"),
        ]
    )
    db_session.commit()
    assert len(svc.agent_task_history()) == 3
    assert len(svc.agent_task_history(agent_name="orion")) == 2
    assert len(svc.agent_task_history(status="done")) == 2
    assert len(svc.agent_task_history(agent_name="NOVA", status="failed")) == 0


# -- export / backup / import -------------------------------------------------


def _seed_rich_memory(db_session, user):
    svc = _service(db_session, user)
    svc.create_memory(content="The user likes mangoes.", kind="fact", persona="shared", title="Fruit")
    svc.create_memory(content="Iqbal is the favourite poet.", kind="learning", persona="unica")
    svc.set_preference("theme", "dark-navy")
    conv = _seed_conversation(db_session, user, title="Mango chat")
    _add_message(db_session, conv.id, "user", "tell me about mangoes")
    _add_message(db_session, conv.id, "assistant", "Mangoes are great.")
    project = Project(user_id=user.id, name="Garden", description="Mango garden")
    db_session.add(project)
    db_session.commit()
    svc.add_project_note(project.id, "Plant mangoes in March.")
    db_session.add(AgentTask(user_id=user.id, agent_name="ORION", title="Research mangoes", status="done"))
    db_session.commit()


def test_export_import_round_trip_merge(db_session):
    owner = _make_user(db_session, "owner")
    _seed_rich_memory(db_session, owner)
    document = export_memory(db_session, owner.id)
    assert document["format"] == "unique-ai-memory-export"
    assert len(document["memories"]) == 3
    assert len(document["messages"]) == 2

    # Import into a fresh user: everything arrives.
    guest = _make_user(db_session, "guest", "GuestPass123")
    result = import_memory(db_session, guest.id, document, mode="merge")
    assert result["counts"]["memories"]["imported"] == 3
    assert result["counts"]["messages"]["imported"] == 2
    assert result["counts"]["preferences"]["imported"] == 1
    assert result["counts"]["projects"]["imported"] == 1
    assert result["counts"]["agent_tasks"]["imported"] == 1
    guest_svc = _service(db_session, guest)
    assert len(guest_svc.list_memories()) == 3
    assert guest_svc.get_preference("theme") == "dark-navy"

    # Importing the same document again merges: duplicates are skipped.
    again = import_memory(db_session, guest.id, document, mode="merge")
    assert again["counts"]["memories"]["imported"] == 0
    assert again["counts"]["memories"]["skipped"] == 3
    assert len(guest_svc.list_memories()) == 3


def test_export_import_replace_wipes_then_restores(db_session):
    owner = _make_user(db_session, "owner")
    _seed_rich_memory(db_session, owner)
    document = export_memory(db_session, owner.id)

    guest = _make_user(db_session, "guest", "GuestPass123")
    guest_svc = _service(db_session, guest)
    guest_svc.create_memory(content="guest-only stale note", persona="shared")
    guest_svc.set_preference("theme", "stale")
    assert len(guest_svc.list_memories()) == 1

    result = import_memory(db_session, guest.id, document, mode="replace")
    assert result["counts"]["memories"]["imported"] == 3
    assert len(guest_svc.list_memories()) == 3
    assert guest_svc.get_preference("theme") == "dark-navy"
    assert guest_svc.search("stale")["memories"] == []


def test_backup_is_encrypted_when_key_set_and_restores(db_session, monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("UNIQUE_AI_SECRET_KEY", Fernet.generate_key().decode())
    owner = _make_user(db_session, "owner")
    _seed_rich_memory(db_session, owner)
    backup = make_backup(db_session, owner.id)
    assert backup["format"] == "unique-ai-memory-backup"
    assert backup["encrypted"] is True
    assert isinstance(backup["data"], str)
    assert "mangoes" not in backup["data"]  # ciphertext, not plaintext

    guest = _make_user(db_session, "guest", "GuestPass123")
    result = import_memory(db_session, guest.id, backup, mode="merge")
    assert result["counts"]["memories"]["imported"] == 3


def test_backup_is_plaintext_when_no_key_and_says_so(db_session, monkeypatch):
    monkeypatch.delenv("UNIQUE_AI_SECRET_KEY", raising=False)
    owner = _make_user(db_session, "owner")
    _service(db_session, owner).create_memory(content="plain note", persona="shared")
    backup = make_backup(db_session, owner.id)
    assert backup["encrypted"] is False
    assert isinstance(backup["data"], dict)
    result = import_memory(db_session, owner.id, backup, mode="merge")
    assert result["counts"]["memories"]["imported"] == 0  # already there
    assert result["counts"]["memories"]["skipped"] == 1


def test_import_rejects_bad_shape_and_bad_mode(db_session):
    owner = _make_user(db_session, "owner")
    with pytest.raises(MemoryValidationError):
        import_memory(db_session, owner.id, {"format": "something-else"}, mode="merge")
    with pytest.raises(MemoryValidationError):
        import_memory(db_session, owner.id, export_memory(db_session, owner.id), mode="overwrite")
    with pytest.raises(MemoryValidationError):
        import_memory(db_session, owner.id, {"format": "unique-ai-memory-export", "version": 99}, mode="merge")
