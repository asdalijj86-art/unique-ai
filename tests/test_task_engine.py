"""Task distribution engine tests (Master Plan 1, Phase 7, plan §4).

Covers: understanding + planning (via the Core Brain), dividing complex
work into subtasks with dependencies (in order), workload-aware
assignment (least-loaded capable agent over a busy specialist), agents
helping one another (a failed subtask is retried once with a different
agent, then honestly failed), progress + dependency tracking, combining
results into one final answer, which-agent-does-what, the simple
request = one subtask / one agent rule, and persistence of the parent
row + subtask rows in SQLite (including the Phase 7 migration for
databases created before this phase).
"""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace

import pytest

from core_brain.brain import CoreBrain
from core_brain.providers.base import ProviderError
from core_brain.providers.mock import MockProvider
from database.models import AgentTask, AuditLog, DistributedTask, User
from database.session import init_db, reset_engine
from task_engine.engine import (
    DistributedTaskNotFound,
    EngineValidationError,
    TaskEngine,
    distributed_task_to_dict,
    progress_for,
)

COMPLEX_REQUEST = (
    "research solar panels then write python code to compare prices "
    "then remind me tomorrow to buy them"
)


# --- helpers ---------------------------------------------------------------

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


def _open_row(db_session, user_id, agent, title="queued work"):
    """A manually-inserted OPEN row (pending) — background load that
    makes an agent busy for the workload tests."""
    db_session.add(AgentTask(
        user_id=user_id, agent_name=agent, title=title,
        status="pending", payload="capability=research", result="",
    ))
    db_session.commit()


class StubBrain:
    """A brain stub: records calls, answers deterministically, and can
    be told to fail for a given agent or message."""

    def __init__(self, fail_agent=None, fail_when=None):
        self.calls: list[tuple[str, str | None]] = []
        self.fail_agent = fail_agent
        self.fail_when = fail_when  # predicate on the message

    def chat(self, message, persona="unica", is_owner=True, agent=None):
        self.calls.append((message, agent))
        if self.fail_agent is not None and agent == self.fail_agent:
            raise ProviderError(f"simulated failure under {agent}")
        if self.fail_when is not None and self.fail_when(message):
            raise ProviderError(f"simulated failure for {message!r}")
        return SimpleNamespace(answer=f"[STUB:{agent}] answer to {message!r}")


# --- understanding + simple-request rule ------------------------------------

def test_simple_request_is_one_subtask_one_agent(db_session):
    """Plan §4: no seven-way split for a simple request — exactly ONE
    subtask, ONE agent."""
    user = _make_user(db_session)
    engine = _engine(db_session, user.id)
    parent = engine.distribute("What is the capital of France?")
    assert parent.status == "done"
    assert parent.intent == "question"
    subtasks = engine.subtasks_for(parent.id)
    assert len(subtasks) == 1
    assert len({row.agent_name for row in subtasks}) == 1
    assert subtasks[0].agent_name == "ORION"  # the question specialist
    assert subtasks[0].status == "done"
    assert subtasks[0].step_index == 0
    assert subtasks[0].depends_on == "[]"
    assert subtasks[0].attempts == 1
    assert "Paris" in subtasks[0].result
    assert "Paris" in parent.combined_answer
    assert progress_for(subtasks) == {
        "total": 1, "done": 1, "failed": 0, "percent": 100,
    }


def test_greeting_is_one_subtask_under_the_general_agent(db_session):
    """A greeting plans to the UNICA persona, not an agent — the engine
    runs that one subtask under ORION (the general agent) instead."""
    user = _make_user(db_session)
    parent = _engine(db_session, user.id).distribute("hello")
    subtasks = _engine(db_session, user.id).subtasks_for(parent.id)
    assert len(subtasks) == 1
    assert subtasks[0].agent_name == "ORION"
    assert subtasks[0].status == "done"


def test_engine_rejects_bad_input(db_session):
    user = _make_user(db_session)
    engine = _engine(db_session, user.id)
    with pytest.raises(EngineValidationError, match="must not be empty"):
        engine.distribute("   ")
    with pytest.raises(EngineValidationError, match="must not be empty"):
        engine.distribute("")
    with pytest.raises(EngineValidationError, match="at most 10000"):
        engine.distribute("x" * 10001)
    with pytest.raises(EngineValidationError, match="persona must be"):
        engine.distribute("hello", persona="uniqa")


# --- complex requests: subtasks + dependencies -------------------------------

def test_complex_request_divides_into_subtasks_with_dependencies(db_session):
    user = _make_user(db_session)
    engine = _engine(db_session, user.id)
    parent = engine.distribute(COMPLEX_REQUEST)
    assert parent.status == "done"
    subtasks = engine.subtasks_for(parent.id)
    assert len(subtasks) == 3
    # Each step routed to its own specialist (per-step classification).
    assert [row.agent_name for row in subtasks] == ["ORION", "NEXUS", "CHRONOS"]
    # Dependencies chain step to step: step 2 waits for step 1, step 3
    # waits for step 2; step 1 waits for nothing.
    assert [json.loads(row.depends_on) for row in subtasks] == [[], [0], [1]]
    assert [row.step_index for row in subtasks] == [0, 1, 2]
    assert all(row.status == "done" for row in subtasks)
    assert all(row.attempts == 1 for row in subtasks)
    assert progress_for(subtasks) == {
        "total": 3, "done": 3, "failed": 0, "percent": 100,
    }


def test_combined_answer_contains_every_subtask_result(db_session):
    user = _make_user(db_session)
    engine = _engine(db_session, user.id)
    parent = engine.distribute(COMPLEX_REQUEST)
    subtasks = engine.subtasks_for(parent.id)
    assert parent.combined_answer.startswith("Combined answer for:")
    for row in subtasks:
        # Every subtask's result — and the agent that produced it —
        # appears in the combined answer.
        assert row.result in parent.combined_answer
        assert f"[{row.agent_name}]" in parent.combined_answer
        assert row.title in parent.combined_answer


def test_subtasks_run_in_dependency_order(db_session):
    """Steps execute in plan order (a step only starts after its
    dependencies are done) — proven by the order the stub brain was
    called in."""
    user = _make_user(db_session)
    stub = StubBrain()
    engine = _engine(db_session, user.id, brain=stub)
    engine.distribute(COMPLEX_REQUEST)
    assert [message for message, _ in stub.calls] == [
        "research solar panels",
        "write python code to compare prices",
        "remind me tomorrow to buy them",
    ]
    assert [agent for _, agent in stub.calls] == ["ORION", "NEXUS", "CHRONOS"]


# --- workload-aware assignment ----------------------------------------------

def test_workload_idle_specialist_leads(db_session):
    user = _make_user(db_session)
    engine = _engine(db_session, user.id)
    parent = engine.distribute("research black holes")
    assert engine.subtasks_for(parent.id)[0].agent_name == "ORION"


def test_workload_busy_specialist_goes_to_least_loaded_agent(db_session):
    """ORION (the research specialist) has 3 open tasks; every other
    agent has 0 — the research subtask goes to the least-loaded
    capable agent (NOVA, first in roster order among the idle agents),
    not to the busy specialist."""
    user = _make_user(db_session)
    for i in range(3):
        _open_row(db_session, user.id, "ORION", title=f"busy work {i}")
    engine = _engine(db_session, user.id)
    parent = engine.distribute("research black holes")
    subtask = engine.subtasks_for(parent.id)[0]
    assert subtask.agent_name == "NOVA"
    assert subtask.status == "done"
    # The workload that decided it is real: ORION still owes 3.
    assert engine._agents.open_task_count("ORION") == 3
    assert engine._agents.open_task_count("NOVA") == 0


def test_workload_busy_specialist_stays_when_still_least_loaded(db_session):
    """ORION has 1 open task, every other agent has 2 — ORION is busy
    but still the least-loaded, so it keeps the step."""
    user = _make_user(db_session)
    _open_row(db_session, user.id, "ORION", title="one busy job")
    for agent in ("NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS"):
        _open_row(db_session, user.id, agent, title=f"busy {agent} 1")
        _open_row(db_session, user.id, agent, title=f"busy {agent} 2")
    engine = _engine(db_session, user.id)
    parent = engine.distribute("research black holes")
    assert engine.subtasks_for(parent.id)[0].agent_name == "ORION"


def test_workload_two_steps_do_not_pile_onto_one_agent(db_session):
    """Both steps of a mixed request would prefer an idle agent — but
    the second step sees the first step's assignment as load, so the
    work spreads instead of piling onto one helper."""
    user = _make_user(db_session)
    _open_row(db_session, user.id, "ORION", title="busy orion")
    _open_row(db_session, user.id, "NEXUS", title="busy nexus")
    engine = _engine(db_session, user.id)
    parent = engine.distribute(
        "research solar panels then write python code to compare prices"
    )
    subtasks = engine.subtasks_for(parent.id)
    # Step 1 (research): ORION busy → NOVA (first idle in roster order).
    # Step 2 (coding): NEXUS busy, NOVA now counted as loaded by step 1
    # → PIXEL (next idle in roster order).
    assert [row.agent_name for row in subtasks] == ["NOVA", "PIXEL"]
    assert all(row.status == "done" for row in subtasks)


# --- failure, help, reassignment ---------------------------------------------

def test_failed_subtask_is_reassigned_once_and_succeeds(db_session):
    """The first attempt fails under ORION; the subtask is handed to
    another agent (NOVA) and finishes there — the work is not dropped."""
    user = _make_user(db_session)
    stub = StubBrain(fail_agent="ORION")
    engine = _engine(db_session, user.id, brain=stub)
    parent = engine.distribute("research black holes")
    assert parent.status == "done"
    subtask = engine.subtasks_for(parent.id)[0]
    assert subtask.agent_name == "NOVA"
    assert subtask.status == "done"
    assert subtask.attempts == 2
    assert "reassigned_from=ORION" in subtask.payload
    assert "[STUB:NOVA]" in subtask.result
    assert "[NOVA]" in parent.combined_answer
    # The handoff is in the audit log.
    audits = db_session.query(AuditLog).filter_by(
        event="task_engine.subtask_reassign"
    ).all()
    assert len(audits) == 1
    assert "ORION to NOVA" in audits[0].detail
    # The failed agent never gets the subtask back: exactly two calls,
    # ORION then NOVA.
    assert [agent for _, agent in stub.calls] == ["ORION", "NOVA"]


def test_failed_twice_is_honestly_failed_not_fabricated(db_session):
    """Every provider fails: the subtask is retried once with another
    agent, fails again, and is marked failed — with both failures
    named and no fabricated result."""
    user = _make_user(db_session)

    class FailingProvider(MockProvider):
        name = "failing"

        def chat(self, messages, **kwargs):
            raise ProviderError("simulated provider failure")

    brain = CoreBrain(providers=[FailingProvider()], sleep_fn=lambda s: None)
    engine = _engine(db_session, user.id, brain=brain)
    parent = engine.distribute("research black holes")
    assert parent.status == "failed"
    subtask = engine.subtasks_for(parent.id)[0]
    assert subtask.status == "failed"
    assert subtask.attempts == 2
    assert "reassigned_from=ORION" in subtask.payload
    # The second agent tried was the least-loaded other agent (NOVA).
    assert subtask.agent_name == "NOVA"
    assert "first attempt (ORION)" in subtask.result
    assert "reassignment (NOVA)" in subtask.result
    assert "All configured providers failed" in subtask.result
    assert "MOCK" not in subtask.result
    # The combined answer says FAILED, honestly, and contains no
    # fabricated answer.
    assert "FAILED" in parent.combined_answer
    assert "MOCK" not in parent.combined_answer
    assert progress_for(engine.subtasks_for(parent.id)) == {
        "total": 1, "done": 0, "failed": 1, "percent": 0,
    }


def test_dependent_step_is_skipped_when_dependency_fails(db_session):
    """Step 1 fails (both attempts); step 2 depends on it, so it is
    marked failed WITHOUT being run — no brain call, no fabricated
    result — and the parent is partially_failed."""
    user = _make_user(db_session)
    stub = StubBrain(fail_when=lambda msg: "research" in msg.lower())
    engine = _engine(db_session, user.id, brain=stub)
    parent = engine.distribute(
        "research solar panels then write python code to compare prices"
    )
    subtasks = engine.subtasks_for(parent.id)
    assert parent.status == "failed"  # nothing finished: 0 of 2 done
    assert subtasks[0].status == "failed"
    assert subtasks[0].attempts == 2
    assert subtasks[1].status == "failed"
    assert subtasks[1].attempts == 0  # never run
    assert "dependency step 0" in subtasks[1].result
    assert "No result was fabricated" in subtasks[1].result
    # The brain was called only for step 1's two attempts — never for
    # the skipped step.
    assert len(stub.calls) == 2
    assert all("research" in msg for msg, _ in stub.calls)
    assert progress_for(subtasks) == {
        "total": 2, "done": 0, "failed": 2, "percent": 0,
    }


def test_partial_failure_combines_done_and_failed_honestly(db_session):
    """One step succeeds, a later independent step fails: the parent is
    partially_failed and the combined answer keeps the finished result
    AND names the failure."""
    user = _make_user(db_session)
    # Two independent steps: split on ";" — neither depends on the other.
    stub = StubBrain(fail_when=lambda msg: "write python code" in msg.lower())
    engine = _engine(db_session, user.id, brain=stub)
    parent = engine.distribute(
        "research solar panels; write python code to compare prices"
    )
    subtasks = engine.subtasks_for(parent.id)
    assert [row.status for row in subtasks] == ["done", "failed"]
    # The planner chains multi-step plans: step 2 depends on step 1 —
    # but step 1 finished, so step 2 genuinely ran (and failed), rather
    # than being skipped.
    assert [json.loads(row.depends_on) for row in subtasks] == [[], [0]]
    assert parent.status == "partially_failed"
    assert "[ORION] research solar panels" in parent.combined_answer
    assert "FAILED" in parent.combined_answer
    assert progress_for(subtasks) == {
        "total": 2, "done": 1, "failed": 1, "percent": 50,
    }


# --- persistence / reads ------------------------------------------------------

def test_distributed_task_and_subtasks_persist_in_sqlite(db_session):
    """The parent row + every subtask row are real SQLite rows, linked
    by distributed_task_id, with real statuses — queryable after the
    distribute call returns."""
    user = _make_user(db_session)
    engine = _engine(db_session, user.id)
    parent = engine.distribute(COMPLEX_REQUEST)
    parent_id = parent.id
    db_session.expire_all()
    stored = (
        db_session.query(DistributedTask).filter_by(id=parent_id).one()
    )
    assert stored.request == COMPLEX_REQUEST
    assert stored.intent == "write_code"  # the "write python code" rule fires first
    assert stored.status == "done"
    assert stored.combined_answer
    rows = (
        db_session.query(AgentTask)
        .filter_by(distributed_task_id=parent_id)
        .order_by(AgentTask.step_index)
        .all()
    )
    assert len(rows) == 3
    assert [row.agent_name for row in rows] == ["ORION", "NEXUS", "CHRONOS"]
    assert all(row.status == "done" for row in rows)
    # The same rows are also the agent task history (shared table).
    assert db_session.query(AgentTask).filter_by(user_id=user.id).count() == 3


def test_get_and_list_distributed_tasks(db_session):
    user = _make_user(db_session)
    engine = _engine(db_session, user.id)
    first = engine.distribute("What is the capital of France?")
    second = engine.distribute("research black holes")
    assert engine.get_distributed_task(first.id).id == first.id
    assert engine.get_distributed_task(second.id).request == "research black holes"
    listed = engine.list_distributed_tasks()
    assert [row.id for row in listed] == [second.id, first.id]  # newest first
    with pytest.raises(DistributedTaskNotFound, match="not found"):
        engine.get_distributed_task(9999)
    # Another user's task is not visible (also a 404, never a leak).
    other = _make_user(db_session, username="guest")
    with pytest.raises(DistributedTaskNotFound, match="not found"):
        TaskEngine(db_session, other.id, brain=_mock_brain()).get_distributed_task(first.id)
    assert TaskEngine(db_session, other.id, brain=_mock_brain()).list_distributed_tasks() == []


def test_distributed_task_to_dict_shape(db_session):
    user = _make_user(db_session)
    engine = _engine(db_session, user.id)
    parent = engine.distribute(COMPLEX_REQUEST)
    body = distributed_task_to_dict(parent, engine.subtasks_for(parent.id))
    assert body["id"] == parent.id
    assert body["request"] == COMPLEX_REQUEST
    assert body["status"] == "done"
    assert body["progress"] == {"total": 3, "done": 3, "failed": 0, "percent": 100}
    assert len(body["subtasks"]) == 3
    first = body["subtasks"][0]
    assert first["agent_name"] == "ORION"
    assert first["depends_on"] == []
    assert first["attempts"] == 1
    assert body["subtasks"][1]["depends_on"] == [0]
    assert body["subtasks"][2]["depends_on"] == [1]


def test_distribute_is_audited(db_session):
    user = _make_user(db_session)
    engine = _engine(db_session, user.id)
    parent = engine.distribute("What is the capital of France?")
    events = [
        row.event
        for row in db_session.query(AuditLog)
        .filter_by(user_id=user.id)
        .order_by(AuditLog.id)
        .all()
    ]
    assert "task_engine.distribute" in events
    assert "task_engine.subtask_complete" in events
    assert "task_engine.complete" in events
    assert f"Distributed task {parent.id} finished" in (
        db_session.query(AuditLog)
        .filter_by(event="task_engine.complete")
        .one()
        .detail
    )


# --- Phase 7 schema migration for pre-existing databases ----------------------

def test_init_db_migrates_pre_phase7_database(tmp_path):
    """A genuine pre-Phase-7 database (agent_tasks WITHOUT the four new
    columns, no distributed_tasks table) gains the columns + table from
    init_db, and a legacy row survives untouched."""
    from config.settings import Settings

    db_file = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(64), "
        "password_hash VARCHAR(512), display_name VARCHAR(128), "
        "is_owner BOOLEAN, is_active BOOLEAN, last_login_at DATETIME, "
        "created_at DATETIME, updated_at DATETIME)"
    )
    conn.execute(
        "CREATE TABLE agent_tasks (id INTEGER PRIMARY KEY, user_id INTEGER, "
        "agent_name VARCHAR(16), title VARCHAR(256), status VARCHAR(16), "
        "payload TEXT, result TEXT, created_at DATETIME, updated_at DATETIME)"
    )
    conn.execute(
        "INSERT INTO agent_tasks (id, user_id, agent_name, title, status, "
        "payload, result) VALUES (1, 1, 'ORION', 'legacy work', 'done', "
        "'capability=research', 'ok')"
    )
    conn.commit()
    conn.close()

    settings = Settings(database_url=f"sqlite:///{db_file}")
    reset_engine()
    try:
        init_db(settings)
    finally:
        reset_engine()
    conn = sqlite3.connect(str(db_file))
    columns = [row[1] for row in conn.execute("PRAGMA table_info(agent_tasks)")]
    for column in ("distributed_task_id", "step_index", "depends_on", "attempts"):
        assert column in columns
    tables = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )]
    assert "distributed_tasks" in tables
    legacy = conn.execute(
        "SELECT title, status, distributed_task_id, step_index, attempts "
        "FROM agent_tasks WHERE id=1"
    ).fetchone()
    assert legacy == ("legacy work", "done", None, None, None)
    conn.close()
    # init_db is idempotent: a second run changes nothing.
    reset_engine()
    try:
        init_db(settings)
    finally:
        reset_engine()
