"""Master Plan 2 v3, Phase 5 tests — seven agents + Central Agent
Controller (v3 §4/§5, supplement §1/§4/§5/§6).

Covers the 39-test matrix items for this phase:
- T-5 — all 7 agents distinct: separate profile, workspace, history;
  no agent can read another's workspace/session.
- T-6 — multi-agent cooperation end-to-end through >=2 agents with a
  correct handoff at each step, final result back to the persona.
- T-7 — Controller distribution + monitoring: routing correct for
  every task type; progress visible; one agent's failure does not
  stop the system; retries stay within the stated limit (1).
Plus the supplement acceptance items: per-agent Start/Pause/Resume/
Stop + Emergency Stop actually halting agent work; tool-registry
permission denial; Core Brain decomposition of a complex task into
steps with the right agents; 400/401/403/423/404 negatives; restart
restores persisted task state.

The agents, workspaces, brain, task engine and permission system
under test are the REUSED Plan 1 machinery (branch master-plan-1,
head c1548b63) — this file proves the Phase 5 wiring around them,
not a second implementation.
"""

from __future__ import annotations

from types import SimpleNamespace

from agents.tool_registry import (
    PermissionCheckedToolRegistry,
    ToolPermissionDenied,
)
from controller.service import AgentController
from core_brain.brain import CoreBrain
from core_brain.providers.base import ProviderError
from core_brain.providers.mock import MockProvider
from database.models import AgentTask, AuditLog, DistributedTask, User
from task_engine.engine import TaskEngine


def _register_and_login(client, username="owner", password="Password123"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


def _guest_headers(client):
    return _register_and_login(client, "guest", "Password123")


def _make_user(db_session, username="owner"):
    user = User(username=username, password_hash="x", is_owner=True)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


class StubBrain:
    """A brain stub: answers deterministically, can be told to fail
    for a given agent or for every message (same pattern as
    tests/test_task_engine.py)."""

    def __init__(self, fail_agent=None, fail_when=None):
        self.calls: list[tuple[str, str | None]] = []
        self.fail_agent = fail_agent
        self.fail_when = fail_when
        self.primary_provider = MockProvider()

    def chat(self, message, persona="unica", is_owner=True, agent=None):
        self.calls.append((message, agent))
        if self.fail_agent is not None and agent == self.fail_agent:
            raise ProviderError(f"simulated failure under {agent}")
        if self.fail_when is not None and self.fail_when(message):
            raise ProviderError(f"simulated failure for {message!r}")
        return SimpleNamespace(answer=f"[STUB:{agent}] answer to {message!r}")


def _mock_brain():
    return CoreBrain(providers=[MockProvider()], sleep_fn=lambda s: None)


# ---------------------------------------------------------------------------
# T-5 — seven distinct agents: profile, workspace, history, separation
# ---------------------------------------------------------------------------


def test_v1_agents_list_seven_distinct(client):
    headers = _owner_headers(client)
    response = client.get("/api/v1/agents", headers=headers)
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
    profile_dirs = set()
    for agent in agents:
        assert agent["description"]
        assert agent["control_state"] == "running"
        assert agent["status"] == "idle"
        assert agent["open_task_count"] == 0
        # Six named Phase 13 permissions, all granted by default.
        assert sorted(agent["permissions"]) == [
            "browse", "files", "integrations", "send_publish", "tasks", "voice",
        ]
        assert all(agent["permissions"].values())
        # Each agent's OWN workspace: a distinct profile directory
        # named after the agent — the Phase 8 pattern this phase
        # reuses and proves separate.
        profile_dir = agent["workspace"]["profile_dir"]
        assert profile_dir.endswith("/" + agent["name"]), profile_dir
        assert agent["workspace"]["status"] == "closed"
        profile_dirs.add(profile_dir)
    assert len(profile_dirs) == 7


def test_v1_agent_detail_has_workspace_history_permissions(client):
    headers = _owner_headers(client)
    body = client.get("/api/v1/agents/nexus", headers=headers).json()
    assert body["name"] == "NEXUS"
    assert body["specialty_capability"] == "coding"
    assert body["workspace"]["profile_dir"].endswith("/NEXUS")
    assert body["permissions"]["tasks"] is True
    assert body["recent_tasks"] == []
    # Case-insensitive, like the unversioned route.
    assert client.get("/api/v1/agents/Orion", headers=headers).json()["name"] == "ORION"
    assert client.get("/api/v1/agents/DANIAL", headers=headers).status_code == 404


def test_no_agent_can_use_another_agents_workspace(client):
    """T-5 separation, enforced at the API layer: an agent context
    (X-Agent-Name) may only drive its OWN workspace. The refusal
    happens before any browser work starts, so no browser launches."""
    headers = _owner_headers(client)
    agent_headers = {**headers, "X-Agent-Name": "ORION"}
    response = client.post(
        "/api/workspaces/NOVA/navigate",
        json={"url": "https://example.com"},
        headers=agent_headers,
    )
    assert response.status_code == 403, response.text
    assert "cannot use NOVA" in response.json()["detail"]


def test_agent_histories_are_separate(client):
    headers = _owner_headers(client)
    first = client.post(
        "/api/agents/orion/task", json={"title": "research black holes"}, headers=headers
    )
    assert first.status_code == 200
    second = client.post(
        "/api/agents/nexus/task", json={"title": "write python code to sort a list"}, headers=headers
    )
    assert second.status_code == 200
    orion = client.get("/api/v1/agents/orion", headers=headers).json()
    nexus = client.get("/api/v1/agents/nexus", headers=headers).json()
    assert [t["id"] for t in orion["recent_tasks"]] == [first.json()["id"]]
    assert [t["id"] for t in nexus["recent_tasks"]] == [second.json()["id"]]
    assert orion["recent_tasks"][0]["agent_name"] == "ORION"
    assert nexus["recent_tasks"][0]["agent_name"] == "NEXUS"


def test_permissions_are_per_agent(client):
    headers = _owner_headers(client)
    revoked = client.post(
        "/api/security/agents/NOVA/permissions",
        json={"permissions": {"browse": False}, "confirm": True},
        headers=headers,
    )
    assert revoked.status_code == 200
    agents = {a["name"]: a for a in client.get("/api/v1/agents", headers=headers).json()}
    assert agents["NOVA"]["permissions"]["browse"] is False
    assert agents["ORION"]["permissions"]["browse"] is True
    # The revoked agent is refused its web work; the other is fine.
    denied = client.post(
        "/api/agents/nova/task",
        json={"title": "search the web for cats", "capability": "web_search"},
        headers=headers,
    )
    assert denied.status_code == 403, denied.text
    allowed = client.post(
        "/api/agents/orion/task",
        json={"title": "research black holes"},
        headers=headers,
    )
    assert allowed.status_code == 200, allowed.text


# ---------------------------------------------------------------------------
# T-6 — cooperation end-to-end, handoff trace
# ---------------------------------------------------------------------------


def test_controller_multi_agent_task_end_to_end(client):
    """T-6: ORION researches → ATLAS files it → CHRONOS schedules the
    follow-up, chained by dependencies, one unified answer back."""
    headers = _owner_headers(client)
    response = client.post(
        "/api/v1/controller/tasks",
        json={"request": "research black holes then read the notes.md file then remind me tomorrow at 9am"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "done"
    # Overall intent is the FIRST matching rule ("read the notes.md
    # file" matches read_document before "research" matches research);
    # the STEPS are still classified one by one, which is what routes
    # each step to its own specialist.
    assert body["intent"] == "read_document"
    assert body["progress"] == {"total": 3, "done": 3, "failed": 0, "percent": 100}
    assert [s["agent_name"] for s in body["subtasks"]] == ["ORION", "ATLAS", "CHRONOS"]
    assert [s["depends_on"] for s in body["subtasks"]] == [[], [0], [1]]
    assert [s["status"] for s in body["subtasks"]] == ["done", "done", "done"]
    # The plan mirrors the run, step for step.
    assert [p["agent"] for p in body["plan"]] == ["ORION", "ATLAS", "CHRONOS"]
    # The unified result carries every agent's part, labelled.
    for agent in ("ORION", "ATLAS", "CHRONOS"):
        assert f"[{agent}]" in body["combined_answer"]
    # Verified before delivery; retry limit stated.
    assert body["verification"]["verified"] is True
    assert body["retry_limit"] == 1
    assert body["max_attempts_per_subtask"] == 2


def test_controller_handoff_trace_after_reassign(client, db_session):
    headers = _owner_headers(client)
    created = client.post(
        "/api/agents/nexus/task",
        json={"title": "write python code to sort a list"},
        headers=headers,
    )
    task_id = created.json()["id"]
    moved = client.post(
        f"/api/agents/tasks/{task_id}/reassign",
        json={"to_agent": "orion"},
        headers=headers,
    )
    assert moved.status_code == 200
    handoffs = client.get("/api/v1/controller/handoffs", headers=headers)
    assert handoffs.status_code == 200
    entries = handoffs.json()
    assert len(entries) >= 1
    entry = next(e for e in entries if e["task_id"] == task_id)
    assert entry["from_agent"] == "NEXUS"
    assert entry["to_agent"] == "ORION"
    assert entry["event"] == "agent.task_reassign"
    # Filtering by the task finds it; another id finds nothing.
    filtered = client.get(
        f"/api/v1/controller/handoffs?task_id={task_id}", headers=headers
    ).json()
    assert [e["task_id"] for e in filtered] == [task_id]
    assert client.get(
        "/api/v1/controller/handoffs?task_id=99999", headers=headers
    ).json() == []


def test_controller_handoff_on_retry_failure(db_session):
    """A failed subtask is handed to another agent with its full
    context, and the handoff is in the trace with the reason."""
    user = _make_user(db_session)
    brain = StubBrain(fail_agent="ORION")
    engine = TaskEngine(db_session, user.id, brain=brain)
    parent = engine.distribute(
        "research black holes then write python code to sort a list"
    )
    assert parent.status == "done"
    subtasks = engine.subtasks_for(parent.id)
    assert len(subtasks) == 2
    first, second = subtasks
    assert first.agent_name == "NOVA"  # reassigned away from ORION
    assert first.attempts == 2  # one failure + one retry, no more
    assert second.agent_name == "NEXUS"
    assert second.attempts == 1
    controller = AgentController(db_session, user.id, brain=brain)
    handoffs = controller.handoffs(task_id=parent.id)
    assert len(handoffs) == 1
    entry = handoffs[0]
    assert entry["from_agent"] == "ORION"
    assert entry["to_agent"] == "NOVA"
    assert entry["distributed_task_id"] == parent.id
    assert "simulated failure under ORION" in entry["reason"]


# ---------------------------------------------------------------------------
# T-7 — routing, progress, failure isolation, retry limit
# ---------------------------------------------------------------------------


def test_routing_table_covers_all_capabilities(client):
    headers = _owner_headers(client)
    routing = client.get("/api/v1/controller/routing", headers=headers).json()
    assert routing["retry_limit"] == 1
    assert routing["max_attempts_per_subtask"] == 2
    by_capability = {c["capability"]: c for c in routing["capabilities"]}
    assert by_capability["research"]["agent"] == "ORION"
    assert by_capability["research"]["permission"] == "browse"
    assert by_capability["web_search"]["agent"] == "NOVA"
    assert by_capability["social_media"]["agent"] == "PIXEL"
    assert by_capability["social_media"]["permission"] == "send_publish"
    assert by_capability["files_documents"]["agent"] == "ATLAS"
    assert by_capability["files_documents"]["permission"] == "files"
    assert by_capability["coding"]["agent"] == "NEXUS"
    assert by_capability["coding"]["permission"] == "tasks"
    assert by_capability["data_analysis"]["agent"] == "QUANTUM"
    assert by_capability["scheduling"]["agent"] == "CHRONOS"


def test_controller_routes_every_task_type_correctly(client):
    """T-7: one request per capability, each lands on its specialist."""
    headers = _owner_headers(client)
    cases = [
        ("research black holes", "ORION"),
        ("search the web for solar panels", "NOVA"),
        ("post about our sale on facebook", "PIXEL"),
        ("read the notes.md file", "ATLAS"),
        ("write python code to sort a list", "NEXUS"),
        ("calculate the average of 10, 20 and 30", "QUANTUM"),
        ("remind me tomorrow at 9am to call mum", "CHRONOS"),
    ]
    for request, expected_agent in cases:
        response = client.post(
            "/api/v1/controller/tasks", json={"request": request}, headers=headers
        )
        assert response.status_code == 201, (request, response.text)
        body = response.json()
        assert body["status"] == "done", (request, body)
        assert len(body["subtasks"]) == 1
        assert body["subtasks"][0]["agent_name"] == expected_agent, request
        assert body["verification"]["verified"] is True


def test_controller_progress_visible(client):
    headers = _owner_headers(client)
    created = client.post(
        "/api/v1/controller/tasks",
        json={"request": "research black holes then read the notes.md file then remind me tomorrow at 9am"},
        headers=headers,
    )
    task_id = created.json()["id"]
    fetched = client.get(f"/api/v1/controller/tasks/{task_id}", headers=headers)
    assert fetched.status_code == 200
    body = fetched.json()
    assert body["progress"] == {"total": 3, "done": 3, "failed": 0, "percent": 100}
    assert [p["status"] for p in body["plan"]] == ["done", "done", "done"]
    listed = client.get("/api/v1/controller/tasks", headers=headers).json()
    assert any(t["id"] == task_id for t in listed)
    assert client.get("/api/v1/controller/tasks/99999", headers=headers).status_code == 404


def test_one_agent_failure_does_not_stop_system(db_session):
    """T-7: ORION fails its step; the step is retried by NOVA, the
    other step still runs, the parent still completes."""
    user = _make_user(db_session)
    brain = StubBrain(fail_agent="ORION")
    engine = TaskEngine(db_session, user.id, brain=brain)
    parent = engine.distribute(
        "research black holes then write python code to sort a list"
    )
    assert parent.status == "done"
    subtasks = engine.subtasks_for(parent.id)
    assert [row.status for row in subtasks] == ["done", "done"]
    assert "[NOVA]" in parent.combined_answer
    assert "[NEXUS]" in parent.combined_answer
    # The system kept going for the other step, and the failed step's
    # first attempt is in the audit trail, not hidden.
    db_session.expire_all()
    failures = (
        db_session.query(AuditLog)
        .filter(AuditLog.event == "task_engine.subtask_fail")
        .all()
    )
    assert len(failures) >= 1


def test_retries_stay_within_stated_limit(db_session):
    """T-7: when the brain fails every attempt, the subtask runs
    exactly twice (1 + 1 reassignment) and then fails honestly —
    never a third attempt, never a fabricated result."""
    user = _make_user(db_session)
    brain = StubBrain(fail_when=lambda message: True)
    engine = TaskEngine(db_session, user.id, brain=brain)
    parent = engine.distribute("research black holes")
    assert parent.status == "failed"
    subtasks = engine.subtasks_for(parent.id)
    assert len(subtasks) == 1
    row = subtasks[0]
    assert row.attempts == 2
    assert row.status == "failed"
    assert "No result was fabricated" in row.result
    assert "ORION" in row.result  # first attempt named
    controller = AgentController(db_session, user.id, brain=brain)
    detail = controller.get_task(parent.id)
    assert detail["verification"]["verified"] is False
    assert detail["retry_limit"] == 1


# ---------------------------------------------------------------------------
# Core Brain decomposition (supplement §1)
# ---------------------------------------------------------------------------


def test_controller_decompose_complex_task(client):
    headers = _owner_headers(client)
    response = client.post(
        "/api/v1/controller/decompose",
        json={"request": "research black holes then write python code to sort a list then remind me tomorrow at 9am"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    # Overall intent is the FIRST matching rule ("write python code"
    # matches write_code before "research" matches research); the
    # steps are classified one by one, which is what routes each step
    # to its own specialist.
    assert body["intent"] == "write_code"
    assert [s["agent"] for s in body["steps"]] == ["ORION", "NEXUS", "CHRONOS"]
    assert [s["depends_on"] for s in body["steps"]] == [[], [0], [1]]
    # Decompose runs nothing: no task rows were created.
    listed = client.get("/api/v1/controller/tasks", headers=headers).json()
    assert listed == []
    assert client.post(
        "/api/v1/controller/decompose", json={"request": ""}, headers=headers
    ).status_code == 400
    assert client.post(
        "/api/v1/controller/decompose", json={"request": "hello"}, headers=headers
    ).json()["steps"][0]["agent"] == "UNICA"  # a greeting plans to
    # the persona, not an agent (the engine runs that step under
    # ORION, the general agent — see test_task_engine.py).


# ---------------------------------------------------------------------------
# Lifecycle: Start / Pause / Resume / Stop + Emergency Stop (supplement §4)
# ---------------------------------------------------------------------------


def test_agent_lifecycle_transitions(client):
    headers = _owner_headers(client)
    # Pause → resume → stop → start, each visible in the v1 detail.
    paused = client.post("/api/v1/agents/nexus/pause", headers=headers)
    assert paused.status_code == 200, paused.text
    assert paused.json()["control_state"] == "paused"
    assert paused.json()["status"] == "paused"
    # Pausing a paused agent is a conflict, not a silent no-op.
    assert client.post("/api/v1/agents/nexus/pause", headers=headers).status_code == 409
    resumed = client.post("/api/v1/agents/nexus/resume", headers=headers)
    assert resumed.status_code == 200
    assert resumed.json()["control_state"] == "running"
    # Resume only works from paused.
    assert client.post("/api/v1/agents/nexus/resume", headers=headers).status_code == 409
    # Stop needs explicit confirmation.
    assert client.post("/api/v1/agents/nexus/stop", headers=headers).status_code == 400
    stopped = client.post(
        "/api/v1/agents/nexus/stop", json={"confirm": True}, headers=headers
    )
    assert stopped.status_code == 200
    assert stopped.json()["control_state"] == "stopped"
    assert client.post(
        "/api/v1/agents/nexus/stop", json={"confirm": True}, headers=headers
    ).status_code == 409
    # Starting a running agent is a conflict too.
    assert client.post("/api/v1/agents/nexus/start", headers=headers).status_code == 200
    assert client.post("/api/v1/agents/nexus/start", headers=headers).status_code == 409
    # Unknown agent → 404; bad lifecycle state is never half-applied.
    assert client.post("/api/v1/agents/DANIAL/pause", headers=headers).status_code == 404


def test_paused_agent_refuses_new_work_and_is_skipped_by_routing(client):
    headers = _owner_headers(client)
    assert client.post("/api/v1/agents/nexus/pause", headers=headers).status_code == 200
    # Direct work for the paused agent: 409.
    refused = client.post(
        "/api/agents/nexus/task",
        json={"title": "write python code to sort a list"},
        headers=headers,
    )
    assert refused.status_code == 409, refused.text
    assert "paused" in refused.json()["detail"]
    # The Controller routes the same work to a RUNNING agent instead.
    routed = client.post(
        "/api/v1/controller/tasks",
        json={"request": "write python code to sort a list"},
        headers=headers,
    )
    assert routed.status_code == 201, routed.text
    assert routed.json()["subtasks"][0]["agent_name"] != "NEXUS"
    assert routed.json()["status"] == "done"
    assert client.post("/api/v1/agents/nexus/resume", headers=headers).status_code == 200


def test_emergency_stop_halts_all_agents_and_they_stay_stopped(client):
    headers = _owner_headers(client)
    stopped = client.post(
        "/api/security/emergency-stop", json={"confirm": True}, headers=headers
    )
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["locked"] is True
    assert stopped.json()["agents_stopped_count"] == 7
    assert sorted(stopped.json()["agents_stopped"]) == [
        "ATLAS", "CHRONOS", "NEXUS", "NOVA", "ORION", "PIXEL", "QUANTUM",
    ]
    agents = client.get("/api/v1/agents", headers=headers).json()
    assert all(a["control_state"] == "stopped" for a in agents)
    # While locked, new agent work is 423 (the lock), not 409.
    assert client.post(
        "/api/agents/nexus/task", json={"title": "hi"}, headers=headers
    ).status_code == 423
    unlocked = client.post(
        "/api/security/unlock", json={"confirm": True}, headers=headers
    )
    assert unlocked.status_code == 200
    # Unlock does NOT restart the agents — they stay stopped until
    # the owner starts them again.
    agents = client.get("/api/v1/agents", headers=headers).json()
    assert all(a["control_state"] == "stopped" for a in agents)
    assert client.post(
        "/api/agents/nexus/task", json={"title": "hi"}, headers=headers
    ).status_code == 409
    assert client.post("/api/v1/agents/nexus/start", headers=headers).status_code == 200
    worked = client.post(
        "/api/agents/nexus/task", json={"title": "hello"}, headers=headers
    )
    assert worked.status_code == 200, worked.text


def test_agent_state_survives_relogin(client):
    headers = _owner_headers(client)
    assert client.post("/api/v1/agents/orion/pause", headers=headers).status_code == 200
    login = client.post(
        "/api/auth/login", json={"username": "owner", "password": "Password123"}
    )
    fresh = {"Authorization": f"Bearer {login.json()['token']}"}
    body = client.get("/api/v1/agents/orion", headers=fresh).json()
    assert body["control_state"] == "paused"
    assert body["status"] == "paused"


def test_agent_context_cannot_change_lifecycle_or_restore(client):
    headers = _owner_headers(client)
    agent_headers = {**headers, "X-Agent-Name": "ORION"}
    assert client.post(
        "/api/v1/agents/nexus/pause", headers=agent_headers
    ).status_code == 403
    assert client.post(
        "/api/v1/controller/restore", headers=agent_headers
    ).status_code == 403


def test_lifecycle_requires_owner(client):
    _owner_headers(client)
    guest = _guest_headers(client)
    assert client.post(
        "/api/v1/agents/nexus/pause", headers=guest
    ).status_code == 403
    assert client.post("/api/v1/agents/nexus/pause").status_code == 401
    assert client.get("/api/v1/agents").status_code == 401


# ---------------------------------------------------------------------------
# Tool Registry (supplement §5)
# ---------------------------------------------------------------------------


def test_tool_registry_describes_tools(client):
    headers = _owner_headers(client)
    body = client.get("/api/v1/controller/tools", headers=headers)
    assert body.status_code == 200
    tools = {t["name"]: t for t in body.json()["tools"]}
    assert sorted(tools) == ["read_document", "run_code"]
    read_doc = tools["read_document"]
    assert read_doc["permission"] == "files"
    assert read_doc["timeout_seconds"] == 30
    assert read_doc["input_schema"] == {"path": "str"}
    assert read_doc["output_schema"]
    assert read_doc["test_case"]
    assert tools["run_code"]["permission"] == "tasks"
    assert tools["run_code"]["timeout_seconds"] == 35


def test_tool_read_document_returns_real_content(client):
    headers = _owner_headers(client)
    response = client.post(
        "/api/v1/controller/tools/read_document/call",
        json={"args": {"path": "README.md"}},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tool"] == "read_document"
    assert "UNIQUE AI" in body["result"]
    assert len(body["result"]) > 500
    # A missing file fails honestly — 502, no fabricated content.
    missing = client.post(
        "/api/v1/controller/tools/read_document/call",
        json={"args": {"path": "no-such-file.md"}},
        headers=headers,
    )
    assert missing.status_code == 502, missing.text


def test_tool_run_code_returns_real_output(client):
    headers = _owner_headers(client)
    response = client.post(
        "/api/v1/controller/tools/run_code/call",
        json={"args": {"code": "print(2 + 2)"}},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["result"].strip() == "4"


def test_tool_permission_denial(client, db_session):
    headers = _owner_headers(client)
    # ATLAS loses "files": its read_document call is refused, audited.
    revoked = client.post(
        "/api/security/agents/ATLAS/permissions",
        json={"permissions": {"files": False}, "confirm": True},
        headers=headers,
    )
    assert revoked.status_code == 200
    denied = client.post(
        "/api/v1/controller/tools/read_document/call",
        json={"agent": "ATLAS", "args": {"path": "README.md"}},
        headers=headers,
    )
    assert denied.status_code == 403, denied.text
    assert "files" in denied.json()["detail"]
    db_session.expire_all()
    audit = (
        db_session.query(AuditLog)
        .filter(AuditLog.event == "tool.denied")
        .all()
    )
    assert len(audit) >= 1
    assert "ATLAS" in audit[-1].detail
    # The owner calling directly (no agent) is not permission-gated —
    # the permission belongs to the agent, not the owner.
    allowed = client.post(
        "/api/v1/controller/tools/read_document/call",
        json={"args": {"path": "README.md"}},
        headers=headers,
    )
    assert allowed.status_code == 200
    # run_code is owner-only as well as permission-gated: a non-owner
    # caller is refused at the registry level.
    registry = PermissionCheckedToolRegistry()
    try:
        registry.call(
            db_session, 1, "run_code", {"code": "print(1)"}, is_owner=False
        )
    except ToolPermissionDenied as exc:
        assert "Only the owner may run code" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("non-owner run_code was not refused")


def test_tool_unknown_is_404(client):
    headers = _owner_headers(client)
    assert client.post(
        "/api/v1/controller/tools/teleport/call",
        json={"args": {}},
        headers=headers,
    ).status_code == 404


# ---------------------------------------------------------------------------
# Negatives: 400 / 401 / 403 / 423 / 404
# ---------------------------------------------------------------------------


def test_controller_submit_negatives(client):
    assert client.post(
        "/api/v1/controller/tasks", json={"request": "hi"}
    ).status_code == 401
    headers = _owner_headers(client)
    guest = _guest_headers(client)
    # Non-owner cannot submit.
    assert client.post(
        "/api/v1/controller/tasks", json={"request": "hi"}, headers=guest
    ).status_code == 403
    # Empty request / bad persona → 400.
    assert client.post(
        "/api/v1/controller/tasks", json={"request": ""}, headers=headers
    ).status_code == 400
    assert client.post(
        "/api/v1/controller/tasks",
        json={"request": "hi", "persona": "uniqa"},
        headers=headers,
    ).status_code == 400
    # Locked → 423 on the mutating call, reads still work.
    assert client.post(
        "/api/security/emergency-stop", json={"confirm": True}, headers=headers
    ).status_code == 200
    assert client.post(
        "/api/v1/controller/tasks", json={"request": "hi"}, headers=headers
    ).status_code == 423
    assert client.get("/api/v1/controller/tasks", headers=headers).status_code == 200
    assert client.post(
        "/api/security/unlock", json={"confirm": True}, headers=headers
    ).status_code == 200


# ---------------------------------------------------------------------------
# Restart restore (supplement §4)
# ---------------------------------------------------------------------------


def test_restore_repairs_interrupted_tasks(client, db_session):
    headers = _owner_headers(client)
    # A standalone task killed mid-run, a distributed task killed
    # mid-run (one subtask done, one running), and one open task that
    # must be LEFT open for resumption.
    db_session.add(AgentTask(
        user_id=1, agent_name="ORION", title="killed mid-run",
        status="running", payload="capability=research", result="",
    ))
    parent = DistributedTask(
        user_id=1, request="research x then remind me",
        intent="research", status="running", combined_answer="",
    )
    db_session.add(parent)
    db_session.flush()
    db_session.add(AgentTask(
        user_id=1, agent_name="ORION", title="research x",
        status="done", payload="capability=research",
        result="finished part", distributed_task_id=parent.id,
        step_index=0, depends_on="[]", attempts=1,
    ))
    db_session.add(AgentTask(
        user_id=1, agent_name="CHRONOS", title="remind me",
        status="running", payload="capability=scheduling", result="",
        distributed_task_id=parent.id, step_index=1,
        depends_on="[0]", attempts=1,
    ))
    db_session.add(AgentTask(
        user_id=1, agent_name="NEXUS", title="queued work",
        status="pending", payload="capability=coding", result="",
    ))
    db_session.commit()

    response = client.post("/api/v1/controller/restore", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["interrupted_tasks_failed"] == 2
    assert body["parents_recomputed"] == 1
    assert body["open_tasks_left"] == 1

    db_session.expire_all()
    killed = db_session.query(AgentTask).filter_by(title="killed mid-run").one()
    assert killed.status == "failed"
    assert "Interrupted by restart" in killed.result
    running_sub = db_session.query(AgentTask).filter_by(title="remind me").one()
    assert running_sub.status == "failed"
    assert "Interrupted by restart" in running_sub.result
    done_sub = db_session.query(AgentTask).filter_by(title="research x").one()
    assert done_sub.status == "done"  # finished work is not rewritten
    parent_row = db_session.query(DistributedTask).filter_by(id=parent.id).one()
    assert parent_row.status == "partially_failed"
    assert "[ORION]" in parent_row.combined_answer  # finished part kept
    assert "FAILED" in parent_row.combined_answer  # failed part named
    queued = db_session.query(AgentTask).filter_by(title="queued work").one()
    assert queued.status == "pending"  # left open, never re-run or faked

    # Idempotent: a second restore finds nothing to repair.
    again = client.post("/api/v1/controller/restore", headers=headers).json()
    assert again == {
        "interrupted_tasks_failed": 0,
        "parents_recomputed": 0,
        "open_tasks_left": 1,
    }
