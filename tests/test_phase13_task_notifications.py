"""Failed-task user notification tests (Master Plan 2 v3, Phase 13 —
re-audit List 2 item 74, traceability matrix P1-9d).

Until Phase 13 a failed subtask left only an audit row; the user was
never told. These tests pin the new behaviour: a finally-failed
subtask (and a failed / partially-failed distributed task) creates a
DB-backed notification retrievable via the store and via the API
router, carrying the task id, subtask, reason and timestamp — while
a first-attempt failure that is then retried successfully notifies
nobody.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from core_brain.brain import CoreBrain
from core_brain.providers.base import ProviderError
from core_brain.providers.mock import MockProvider
from database.migrations import apply_migrations, get_schema_version
from database.models import Base, Session as DbSession, TaskNotification, User
from database.session import get_db
from security.tokens import generate_token, hash_token
from task_engine.engine import TaskEngine
from task_engine.notifications import (
    NotificationNotFound,
    create_notification,
    get_notification,
    list_notifications,
    mark_notification_read,
    notification_to_dict,
    unread_count,
)
from task_engine.notify_api import router as notifications_router


def _make_user(db_session, username="owner"):
    user = User(username=username, password_hash="x", is_owner=True)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _mock_brain():
    return CoreBrain(providers=[MockProvider()], sleep_fn=lambda s: None)


def _engine(db_session, user_id=1, brain=None):
    return TaskEngine(db_session, user_id, brain=brain or _mock_brain())


class StubBrain:
    """A brain stub that can be told to fail for a given message."""

    def __init__(self, fail_agent=None, fail_when=None):
        self.calls: list[tuple[str, str | None]] = []
        self.fail_agent = fail_agent
        self.fail_when = fail_when

    def chat(self, message, persona="unica", is_owner=True, agent=None):
        self.calls.append((message, agent))
        if self.fail_agent is not None and agent == self.fail_agent:
            raise ProviderError(f"simulated failure under {agent}")
        if self.fail_when is not None and self.fail_when(message):
            raise ProviderError(f"simulated failure for {message!r}")
        return SimpleNamespace(answer=f"[STUB:{agent}] answer to {message!r}")


def _failing_brain():
    class FailingProvider(MockProvider):
        name = "failing"

        def chat(self, messages, **kwargs):
            raise ProviderError("simulated provider failure")

    return CoreBrain(providers=[FailingProvider()], sleep_fn=lambda s: None)


# --- engine wiring: a failing subtask notifies ------------------------------

def test_failing_subtask_produces_notification(db_session):
    user = _make_user(db_session)
    engine = _engine(db_session, user.id, brain=_failing_brain())
    parent = engine.distribute("research black holes")
    assert parent.status == "failed"
    subtask = engine.subtasks_for(parent.id)[0]
    assert subtask.status == "failed"

    rows = list_notifications(db_session, user.id)
    assert len(rows) == 2  # one per failed subtask + one task-level
    subtask_notes = [r for r in rows if r.kind == "subtask_failed"]
    task_notes = [r for r in rows if r.kind == "task_failed"]
    assert len(subtask_notes) == 1
    assert len(task_notes) == 1

    note = subtask_notes[0]
    # Content: task id, subtask, reason, timestamp.
    assert note.distributed_task_id == parent.id
    assert note.subtask_id == subtask.id
    assert note.agent_name == "NOVA"  # the agent that finally failed
    assert note.title == subtask.title
    assert "first attempt (ORION)" in note.reason
    assert "reassignment (NOVA)" in note.reason
    assert note.created_at is not None
    assert note.status == "unread"

    task_note = task_notes[0]
    assert task_note.distributed_task_id == parent.id
    assert "partially_failed" not in task_note.reason
    assert "failed" in task_note.reason
    assert "1 subtask(s) failed" in task_note.reason

    data = notification_to_dict(note)
    assert data["distributed_task_id"] == parent.id
    assert data["subtask_id"] == subtask.id
    assert data["title"] == subtask.title
    assert data["reason"] == note.reason
    assert data["created_at"] is not None


def test_skipped_dependency_subtask_notifies(db_session):
    user = _make_user(db_session)
    stub = StubBrain(fail_when=lambda msg: "research" in msg.lower())
    engine = _engine(db_session, user.id, brain=stub)
    parent = engine.distribute(
        "research solar panels then write python code to compare prices"
    )
    assert parent.status == "failed"
    subtasks = engine.subtasks_for(parent.id)
    assert [row.status for row in subtasks] == ["failed", "failed"]
    assert subtasks[1].attempts == 0  # skipped, never run

    rows = list_notifications(db_session, user.id)
    subtask_notes = [r for r in rows if r.kind == "subtask_failed"]
    assert len(subtask_notes) == 2
    skipped = next(r for r in subtask_notes if r.subtask_id == subtasks[1].id)
    assert "dependency step 0" in skipped.reason
    assert "No result was fabricated" in skipped.reason
    assert unread_count(db_session, user.id) == 3  # 2 subtask + 1 task


def test_partial_failure_notifies_failed_subtask_and_task(db_session):
    user = _make_user(db_session)
    stub = StubBrain(fail_when=lambda msg: "write python code" in msg.lower())
    engine = _engine(db_session, user.id, brain=stub)
    parent = engine.distribute(
        "research solar panels; write python code to compare prices"
    )
    assert parent.status == "partially_failed"
    subtasks = engine.subtasks_for(parent.id)
    assert [row.status for row in subtasks] == ["done", "failed"]

    rows = list_notifications(db_session, user.id)
    assert len(rows) == 2
    subtask_note = next(r for r in rows if r.kind == "subtask_failed")
    assert subtask_note.subtask_id == subtasks[1].id
    assert subtask_note.title == subtasks[1].title
    task_note = next(r for r in rows if r.kind == "task_failed")
    assert task_note.distributed_task_id == parent.id
    assert "1 subtask(s) failed" in task_note.reason


def test_first_attempt_failure_then_success_notifies_nobody(db_session):
    """A failure that is retried successfully is NOT a user
    notification — only the final failure notifies."""
    user = _make_user(db_session)
    stub = StubBrain(fail_agent="ORION")
    engine = _engine(db_session, user.id, brain=stub)
    parent = engine.distribute("research black holes")
    assert parent.status == "done"
    assert list_notifications(db_session, user.id) == []
    assert unread_count(db_session, user.id) == 0


def test_successful_task_notifies_nobody(db_session):
    user = _make_user(db_session)
    parent = _engine(db_session, user.id).distribute(
        "What is the capital of France?"
    )
    assert parent.status == "done"
    assert list_notifications(db_session, user.id) == []


# --- store: read / mark-read / isolation -------------------------------------

def test_notification_store_read_and_mark_read(db_session):
    user = _make_user(db_session)
    other = _make_user(db_session, username="guest")
    first = create_notification(
        db_session, user.id, kind="subtask_failed",
        title="research black holes", reason="both attempts failed",
        distributed_task_id=7, subtask_id=9, agent_name="ORION",
    )
    second = create_notification(
        db_session, user.id, kind="task_failed",
        title="research black holes", reason="task failed",
        distributed_task_id=7,
    )
    create_notification(
        db_session, other.id, kind="subtask_failed",
        title="other user's task", reason="not mine",
        distributed_task_id=8,
    )

    mine = list_notifications(db_session, user.id)
    assert [r.id for r in mine] == [second.id, first.id]  # newest first
    assert unread_count(db_session, user.id) == 2
    assert len(list_notifications(db_session, other.id)) == 1

    # Unread-only filter + mark-read.
    assert len(list_notifications(db_session, user.id, unread_only=True)) == 2
    read = mark_notification_read(db_session, user.id, first.id)
    assert read.status == "read"
    assert unread_count(db_session, user.id) == 1
    assert len(list_notifications(db_session, user.id, unread_only=True)) == 1
    # Marking read again is a no-op, not an error.
    assert mark_notification_read(db_session, user.id, first.id).status == "read"

    # Another user's notification is invisible to me.
    assert get_notification(db_session, user.id, 999999) is None
    with pytest.raises(NotificationNotFound, match="not found"):
        mark_notification_read(db_session, user.id, 999999)
    # The other user's row still exists for them.
    assert get_notification(db_session, other.id, first.id) is None


def test_create_notification_rejects_bad_kind(db_session):
    user = _make_user(db_session)
    with pytest.raises(ValueError, match="kind must be"):
        create_notification(
            db_session, user.id, kind="bogus", title="t", reason="r"
        )


# --- migration: v5 creates the table on a pre-Phase-13 database -------------

def test_migration_v5_creates_table_on_pre_phase13_db(tmp_path):
    from database.migrations import _migration_table

    engine = create_engine(
        f"sqlite:///{tmp_path}/mig.db",
        connect_args={"check_same_thread": False},
    )
    # Simulate a Phase 12 (v4) database: every table except
    # task_notifications, with schema_migrations at version 4.
    tables = [
        t for name, t in Base.metadata.tables.items()
        if name != "task_notifications"
    ]
    Base.metadata.create_all(bind=engine, tables=tables)
    assert "task_notifications" not in inspect(engine).get_table_names()
    _migration_table().create(bind=engine, checkfirst=True)
    with engine.begin() as conn:
        for version in (1, 2, 3, 4):
            conn.execute(
                _migration_table().insert().values(
                    version=version,
                    applied_at=datetime.now(timezone.utc),
                )
            )
    assert get_schema_version(engine) == 4

    assert apply_migrations(engine) == 5
    assert get_schema_version(engine) == 5
    assert "task_notifications" in inspect(engine).get_table_names()
    # Idempotent: a second run changes nothing.
    assert apply_migrations(engine) == 5
    engine.dispose()


# --- API router (mounted on a minimal app — backend/main.py mounting is
# the coordinator's step; the router itself is exercised here) ----------

def _router_client(db_session):
    factory = sessionmaker(
        bind=db_session.get_bind(), autoflush=False, autocommit=False, future=True
    )

    def override_get_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app = FastAPI()
    app.include_router(notifications_router)
    app.dependency_overrides[get_db] = override_get_db
    return TestClient(app)


def _bearer_for(db_session, user):
    token = generate_token()
    db_session.add(DbSession(
        user_id=user.id,
        token_hash=hash_token(token),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=72),
    ))
    db_session.commit()
    return {"Authorization": f"Bearer {token}"}


def test_router_lists_and_marks_notifications_read(db_session):
    user = _make_user(db_session)
    engine = _engine(db_session, user.id, brain=_failing_brain())
    parent = engine.distribute("research black holes")
    assert parent.status == "failed"

    client = _router_client(db_session)
    headers = _bearer_for(db_session, user)

    listed = client.get("/api/v1/task-notifications", headers=headers)
    assert listed.status_code == 200
    body = listed.json()
    assert body["unread_count"] == 2
    assert len(body["notifications"]) == 2
    first = body["notifications"][0]
    assert first["distributed_task_id"] == parent.id
    assert first["title"]
    assert first["reason"]
    assert first["created_at"]

    got = client.get(
        f"/api/v1/task-notifications/{first['id']}", headers=headers
    )
    assert got.status_code == 200
    assert got.json()["id"] == first["id"]

    read = client.post(
        f"/api/v1/task-notifications/{first['id']}/read", headers=headers
    )
    assert read.status_code == 200
    assert read.json()["status"] == "read"

    unread = client.get(
        "/api/v1/task-notifications?unread_only=true", headers=headers
    )
    assert unread.status_code == 200
    assert unread.json()["unread_count"] == 1
    assert len(unread.json()["notifications"]) == 1


def test_router_requires_auth_and_scopes_to_owner(db_session):
    user = _make_user(db_session)
    other = _make_user(db_session, username="guest")
    note = create_notification(
        db_session, user.id, kind="subtask_failed",
        title="research black holes", reason="both attempts failed",
        distributed_task_id=7, subtask_id=9, agent_name="ORION",
    )
    client = _router_client(db_session)

    assert client.get("/api/v1/task-notifications").status_code == 401
    assert client.get(
        "/api/v1/task-notifications",
        headers={"Authorization": "Bearer nonsense"},
    ).status_code == 401

    # The other user sees none of my notifications, and cannot read one.
    other_headers = _bearer_for(db_session, other)
    assert client.get(
        "/api/v1/task-notifications", headers=other_headers
    ).json()["notifications"] == []
    assert client.get(
        f"/api/v1/task-notifications/{note.id}", headers=other_headers
    ).status_code == 404
    assert client.post(
        f"/api/v1/task-notifications/{note.id}/read", headers=other_headers
    ).status_code == 404
    assert client.get(
        "/api/v1/task-notifications/999999",
        headers=_bearer_for(db_session, user),
    ).status_code == 404
