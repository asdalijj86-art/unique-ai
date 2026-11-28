"""Unit tests for the UNIQUE AI database layer (Master Plan 1, Phase 2).

Covers CRUD + constraints for every model: users, sessions, memories,
conversations (+messages), preferences, projects, agent_tasks, audit_logs,
and created/updated timestamps.
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError

from database.models import (
    AgentTask,
    AuditLog,
    Conversation,
    ConversationMessage,
    Memory,
    Preference,
    Project,
    Session,
    User,
)
from security.auth import register_user


def _make_user(db_session, username="owner", password="Password123"):
    return register_user(db_session, username, password)


def test_create_user_and_timestamps(db_session):
    user = _make_user(db_session)
    assert user.id is not None
    assert user.created_at is not None
    assert user.updated_at is not None
    assert user.is_owner is True  # first user becomes the owner
    assert user.password_hash != "Password123"  # never stored in plaintext
    assert user.password_hash.startswith("$argon2")


def test_duplicate_username_rejected(db_session):
    _make_user(db_session, "owner")
    with pytest.raises(Exception):
        register_user(db_session, "owner", "OtherPass123")


def test_second_user_is_not_owner(db_session):
    _make_user(db_session, "owner")
    second = _make_user(db_session, "guest", "GuestPass123")
    assert second.is_owner is False


def test_memory_crud_per_persona(db_session):
    user = _make_user(db_session)
    mem = Memory(user_id=user.id, persona="unica", kind="long_term",
                 title="Likes", content="User likes Urdu poetry.")
    db_session.add(mem)
    db_session.commit()
    assert mem.id is not None and mem.created_at is not None

    found = db_session.query(Memory).filter(
        Memory.user_id == user.id, Memory.persona == "unica", Memory.kind == "long_term"
    ).all()
    assert len(found) == 1 and found[0].content == "User likes Urdu poetry."

    # Update bumps updated_at content; delete removes the row.
    found[0].content = "User likes Urdu poetry and mangoes."
    db_session.commit()
    db_session.delete(found[0])
    db_session.commit()
    assert db_session.query(Memory).filter(Memory.user_id == user.id).count() == 0


def test_memory_short_term_vs_long_term(db_session):
    user = _make_user(db_session)
    db_session.add_all([
        Memory(user_id=user.id, persona="unique", kind="short_term", content="s1"),
        Memory(user_id=user.id, persona="unique", kind="long_term", content="l1"),
        Memory(user_id=user.id, persona="unica", kind="long_term", content="l2"),
    ])
    db_session.commit()
    assert db_session.query(Memory).filter(Memory.kind == "short_term").count() == 1
    assert db_session.query(Memory).filter(Memory.kind == "long_term").count() == 2


def test_conversation_with_messages(db_session):
    user = _make_user(db_session)
    conv = Conversation(user_id=user.id, persona="unica", title="First chat")
    conv.messages = [
        ConversationMessage(role="user", content="Hello"),
        ConversationMessage(role="assistant", content="Salam!"),
    ]
    db_session.add(conv)
    db_session.commit()
    loaded = db_session.query(Conversation).filter(Conversation.id == conv.id).first()
    assert len(loaded.messages) == 2
    assert [m.role for m in loaded.messages] == ["user", "assistant"]


def test_preference_unique_per_user(db_session):
    user = _make_user(db_session)
    db_session.add(Preference(user_id=user.id, key="voice", value="female"))
    db_session.commit()
    db_session.add(Preference(user_id=user.id, key="voice", value="male"))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()
    pref = db_session.query(Preference).filter(
        Preference.user_id == user.id, Preference.key == "voice").first()
    assert pref.value == "female"
    # Same key for a different user is fine.
    other = _make_user(db_session, "guest2", "GuestPass123")
    db_session.add(Preference(user_id=other.id, key="voice", value="male"))
    db_session.commit()


def test_project_crud(db_session):
    user = _make_user(db_session)
    proj = Project(user_id=user.id, name="Video series", description="60-second stories")
    db_session.add(proj)
    db_session.commit()
    proj.name = "Video series v2"
    db_session.commit()
    assert db_session.query(Project).filter(Project.id == proj.id).first().name == "Video series v2"
    db_session.delete(proj)
    db_session.commit()
    assert db_session.query(Project).count() == 0


def test_agent_task_statuses(db_session):
    user = _make_user(db_session)
    agents = ["ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS"]
    for name in agents:
        db_session.add(AgentTask(user_id=user.id, agent_name=name, title=f"Task for {name}"))
    db_session.commit()
    assert db_session.query(AgentTask).filter(AgentTask.user_id == user.id).count() == 7
    task = db_session.query(AgentTask).filter(AgentTask.agent_name == "ORION").first()
    task.status = "running"
    task.result = ""
    db_session.commit()
    task.status = "done"
    task.result = "Research complete."
    db_session.commit()
    assert db_session.query(AgentTask).filter(AgentTask.status == "done").count() == 1


def test_session_row_and_audit_log(db_session):
    user = _make_user(db_session)
    from security.tokens import expiry_datetime, generate_token, hash_token
    token = generate_token()
    db_session.add(Session(user_id=user.id, token_hash=hash_token(token),
                           expires_at=expiry_datetime(72)))
    db_session.commit()
    assert db_session.query(Session).filter(Session.user_id == user.id).count() == 1

    from security.audit import write_audit_log
    entry = write_audit_log(db_session, "auth.login_success", user_id=user.id, detail="test")
    assert entry.id is not None and entry.created_at is not None
    assert db_session.query(AuditLog).filter(AuditLog.event == "auth.login_success").count() == 1


def test_cascade_delete_removes_user_data(db_session):
    user = _make_user(db_session)
    db_session.add(Memory(user_id=user.id, persona="unica", kind="long_term", content="x"))
    db_session.add(Project(user_id=user.id, name="p"))
    db_session.commit()
    db_session.delete(user)
    db_session.commit()
    assert db_session.query(Memory).count() == 0
    assert db_session.query(Project).count() == 0
