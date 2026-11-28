"""Seven-agent tests (Master Plan 1, Phase 6, plan §3).

Covers: the roster (7 agents, specialties, equal capabilities — every
agent accepts every capability type), the agent service (dispatch by
name / by capability, workload counts, task history, reassign/handoff),
brain routing (planning picks the right specialist per request type,
per-step routing for mixed requests, and the any-agent override), and
the UNIQUE/UNICA direct-performance guarantee (both personas can do
every task directly, without an agent as a middleman).
"""

from __future__ import annotations

import pytest

from agents.roster import (
    AGENT_NAMES,
    CAPABILITIES,
    AgentDefinition,
    UnknownAgentError,
    UnknownCapabilityError,
    agent_for_capability,
    agent_for_intent,
    get_agent,
    is_valid_agent,
    list_agents,
)
from agents.service import (
    AgentNotFound,
    AgentService,
    AgentValidationError,
    task_to_dict,
)
from core_brain.brain import BrainError, CoreBrain
from core_brain.planning import AGENT_FOR_INTENT, plan_for
from core_brain.providers.mock import MockProvider
from database.models import AgentTask, AuditLog, User
from personalities import get_persona, list_personas


# --- Roster ---------------------------------------------------------------

def test_roster_has_all_seven_agents_in_plan_order():
    assert AGENT_NAMES == (
        "ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS",
    )
    assert [a.name for a in list_agents()] == list(AGENT_NAMES)


def test_roster_specialties():
    assert get_agent("ORION").specialty == "Research"
    assert get_agent("NOVA").specialty == "Web Search"
    assert get_agent("PIXEL").specialty == "Social Media"
    assert get_agent("ATLAS").specialty == "Files and Documents"
    assert get_agent("NEXUS").specialty == "Coding and Programming"
    assert get_agent("QUANTUM").specialty == "Data Analysis"
    assert get_agent("CHRONOS").specialty == "Scheduling and Tasks"
    for agent in list_agents():
        assert agent.description.strip()
        assert agent.name in agent.description


def test_roster_specialty_capabilities_cover_all_capabilities_once():
    specialties = [a.specialty_capability for a in list_agents()]
    assert sorted(specialties) == sorted(CAPABILITIES)


def test_equal_capabilities_every_agent_accepts_every_capability():
    """The plan §3 rule, structurally: every agent's capability set IS
    the full set, and can_execute() is True for all 7 × 7 pairs."""
    assert len(CAPABILITIES) == 7
    for agent in list_agents():
        assert tuple(agent.capabilities) == CAPABILITIES
        for capability in CAPABILITIES:
            assert agent.can_execute(capability) is True


def test_roster_name_lookup_is_case_insensitive():
    assert get_agent("nexus").name == "NEXUS"
    assert get_agent("  orion ").name == "ORION"
    assert is_valid_agent("QuAnTuM") is True
    assert is_valid_agent("danial") is False  # the old roster is gone
    assert is_valid_agent("") is False
    with pytest.raises(UnknownAgentError, match="Unknown agent"):
        get_agent("DANIAL")


def test_roster_unknown_capability_rejected():
    with pytest.raises(UnknownCapabilityError, match="Unknown capability"):
        list_agents()[0].can_execute("teleport")
    with pytest.raises(UnknownCapabilityError, match="Unknown capability"):
        agent_for_capability("teleport")


def test_default_routing_by_capability():
    assert agent_for_capability("research") == "ORION"
    assert agent_for_capability("web_search") == "NOVA"
    assert agent_for_capability("social_media") == "PIXEL"
    assert agent_for_capability("files_documents") == "ATLAS"
    assert agent_for_capability("coding") == "NEXUS"
    assert agent_for_capability("data_analysis") == "QUANTUM"
    assert agent_for_capability("scheduling") == "CHRONOS"


def test_default_routing_by_intent_matches_roster():
    assert agent_for_intent("research") == "ORION"
    assert agent_for_intent("web_search") == "NOVA"
    assert agent_for_intent("social_media") == "PIXEL"
    assert agent_for_intent("read_document") == "ATLAS"
    assert agent_for_intent("write_code") == "NEXUS"
    assert agent_for_intent("run_code") == "NEXUS"
    assert agent_for_intent("data_analysis") == "QUANTUM"
    assert agent_for_intent("scheduling") == "CHRONOS"
    # The planner's copy of the map is the roster's map (no drift).
    assert AGENT_FOR_INTENT["research"] == "ORION"
    assert AGENT_FOR_INTENT["scheduling"] == "CHRONOS"


# --- Service helpers ------------------------------------------------------

def _make_user(db_session, username="owner"):
    user = User(username=username, password_hash="x", is_owner=True)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _mock_brain():
    return CoreBrain(providers=[MockProvider()], sleep_fn=lambda s: None)


def _service(db_session, user_id=1, brain=None):
    return AgentService(db_session, user_id, brain=brain or _mock_brain())


# --- Service: dispatch + execution ----------------------------------------

def test_service_dispatch_by_name_runs_task(db_session):
    user = _make_user(db_session)
    task = _service(db_session, user.id).create_task(
        "NEXUS", "What is the capital of France?"
    )
    assert task.agent_name == "NEXUS"
    assert task.status == "done"
    assert "Paris" in task.result
    assert task.payload.startswith("capability=coding")  # NEXUS specialty
    assert task_to_dict(task)["capability"] == "coding"


def test_service_dispatch_by_capability_picks_specialist(db_session):
    user = _make_user(db_session)
    service = _service(db_session, user.id)
    assert service.dispatch_by_capability("scheduling", "remind me to call mum").agent_name == "CHRONOS"
    assert service.dispatch_by_capability("coding", "write python code to sort a list").agent_name == "NEXUS"
    assert service.dispatch_by_capability("research", "research black holes").agent_name == "ORION"


def test_service_dispatch_without_agent_or_capability_classifies_title(db_session):
    user = _make_user(db_session)
    task = _service(db_session, user.id).dispatch("research black holes")
    assert task.agent_name == "ORION"
    assert task.status == "done"


def test_equal_capabilities_every_agent_runs_every_capability(db_session):
    """All 7 agents × all 7 capabilities: each pair runs to done with a
    real (mock-provider) brain answer as the result."""
    user = _make_user(db_session)
    service = _service(db_session, user.id)
    for agent in list_agents():
        for capability in CAPABILITIES:
            task = service.create_task(
                agent.name,
                f"Do a {capability} job: test {agent.name} {capability}",
                capability=capability,
            )
            assert task.agent_name == agent.name, (agent.name, capability)
            assert task.status == "done", (agent.name, capability, task.result)
            assert task.result.strip(), (agent.name, capability)
    assert db_session.query(AgentTask).filter_by(user_id=user.id).count() == 49


def test_service_task_runs_through_brain_with_agent_override(db_session):
    """A task's brain turn runs under the named agent (plan steps carry
    that agent), even when the capability is not its specialty."""
    user = _make_user(db_session)
    service = _service(db_session, user.id)
    task = service.create_task(
        "PIXEL", "research black holes", capability="research"
    )
    assert task.agent_name == "PIXEL"
    assert task.status == "done"
    assert "capability=research" in task.payload


def test_service_failed_task_is_failed_not_fabricated(db_session):
    """When every provider fails, the task is honestly ``failed`` with
    the error as its result — never a made-up answer."""
    from core_brain.providers.base import ProviderError

    class FailingProvider(MockProvider):
        name = "failing"

        def chat(self, messages, **kwargs):
            raise ProviderError("simulated provider failure")

    user = _make_user(db_session)
    brain = CoreBrain(providers=[FailingProvider()], sleep_fn=lambda s: None)
    task = _service(db_session, user.id, brain=brain).create_task(
        "ORION", "research black holes"
    )
    assert task.status == "failed"
    assert "All configured providers failed" in task.result
    assert "MOCK" not in task.result


def test_service_rejects_bad_input(db_session):
    user = _make_user(db_session)
    service = _service(db_session, user.id)
    with pytest.raises(AgentValidationError, match="Unknown agent"):
        service.create_task("DANIAL", "hello")
    with pytest.raises(AgentValidationError, match="must not be empty"):
        service.create_task("ORION", "   ")
    with pytest.raises(AgentValidationError, match="Unknown capability"):
        service.create_task("ORION", "hello", capability="teleport")
    with pytest.raises(AgentValidationError, match="at most 256"):
        service.create_task("ORION", "x" * 257)


# --- Service: status / workload / history ---------------------------------

def test_service_status_idle_then_working(db_session):
    user = _make_user(db_session)
    service = _service(db_session, user.id)
    assert service.status_for("NEXUS") == {
        "name": "NEXUS", "status": "idle", "open_task_count": 0,
    }
    # A manually-inserted open row (as the Phase 7 engine would leave
    # one) makes the agent "working".
    db_session.add(AgentTask(
        user_id=user.id, agent_name="NEXUS", title="queued work",
        status="pending", payload="", result="",
    ))
    db_session.commit()
    assert service.status_for("nexus")["status"] == "working"
    assert service.status_for("NEXUS")["open_task_count"] == 1
    # A finished row does not count as open work.
    db_session.add(AgentTask(
        user_id=user.id, agent_name="NEXUS", title="finished work",
        status="done", payload="", result="ok",
    ))
    db_session.commit()
    assert service.status_for("NEXUS")["open_task_count"] == 1
    assert service.status_for("ORION")["open_task_count"] == 0


def test_service_agents_with_status_covers_roster(db_session):
    user = _make_user(db_session)
    rows = _service(db_session, user.id).agents_with_status()
    assert [r["name"] for r in rows] == list(AGENT_NAMES)
    assert all(r["status"] == "idle" for r in rows)
    assert all(r["open_task_count"] == 0 for r in rows)
    assert all(r["capabilities"] == list(CAPABILITIES) for r in rows)
    assert all(r["specialty"] for r in rows)


def test_service_task_history_filters_by_agent_and_status(db_session):
    user = _make_user(db_session)
    service = _service(db_session, user.id)
    service.create_task("ORION", "research black holes")
    service.create_task("NEXUS", "write python code to sort a list")
    service.create_task("ORION", "research solar panels")
    assert len(service.task_history()) == 3
    assert len(service.task_history(agent_name="orion")) == 2
    assert len(service.task_history(agent_name="NEXUS")) == 1
    assert len(service.task_history(status="done")) == 3
    assert len(service.task_history(status="failed")) == 0
    assert len(service.task_history(agent_name="ORION", status="done")) == 2
    with pytest.raises(AgentValidationError, match="status must be"):
        service.task_history(status="bogus")


# --- Service: cooperation / reassign --------------------------------------

def test_service_reassign_moves_row_and_audits(db_session):
    user = _make_user(db_session)
    service = _service(db_session, user.id)
    task = service.create_task(
        "NEXUS", "write python code to sort a list",
        detail="Use only the standard library.",
    )
    assert task.status == "done"
    moved = service.reassign(task.id, "orion")
    assert moved.id == task.id
    assert moved.agent_name == "ORION"
    assert moved.status == "reassigned"
    # Shared context travels on the row: title, capability, detail and
    # the first agent's result are all still there.
    assert moved.title == task.title
    assert "capability=coding" in moved.payload
    assert "Use only the standard library." in moved.payload
    assert "reassigned_from=NEXUS" in moved.payload
    assert moved.result == task.result
    # History follows the move: ORION now shows it, NEXUS no longer does.
    assert [t.id for t in service.task_history(agent_name="ORION")] == [task.id]
    assert service.task_history(agent_name="NEXUS") == []
    # A reassigned task is still open work — for its NEW agent.
    assert service.open_task_count("ORION") == 1
    assert service.open_task_count("NEXUS") == 0
    assert service.status_for("ORION")["status"] == "working"
    # The move is in the audit log.
    audits = db_session.query(AuditLog).filter_by(event="agent.task_reassign").all()
    assert len(audits) == 1
    assert "NEXUS to ORION" in audits[0].detail


def test_service_reassign_rejects_bad_moves(db_session):
    user = _make_user(db_session)
    service = _service(db_session, user.id)
    task = service.create_task("NEXUS", "write python code to sort a list")
    with pytest.raises(AgentValidationError, match="already assigned to NEXUS"):
        service.reassign(task.id, "nexus")
    with pytest.raises(AgentValidationError, match="Unknown agent"):
        service.reassign(task.id, "DANIAL")
    with pytest.raises(AgentNotFound, match="not found"):
        service.reassign(9999, "ORION")
    # Another user's task cannot be reassigned (scoped to the caller).
    other = _make_user(db_session, username="guest")
    with pytest.raises(AgentNotFound, match="not found"):
        AgentService(db_session, other.id, brain=_mock_brain()).reassign(task.id, "ORION")


# --- Brain routing ---------------------------------------------------------

def test_planning_routes_each_intent_to_its_specialist():
    assert plan_for("research", "research black holes").steps[0].agent == "ORION"
    assert plan_for("question", "What is the capital of France?").steps[0].agent == "ORION"
    assert plan_for("web_search", "search the web for cheap flights").steps[0].agent == "NOVA"
    assert plan_for("social_media", "post this on facebook").steps[0].agent == "PIXEL"
    assert plan_for("read_document", "read the file notes.md").steps[0].agent == "ATLAS"
    assert plan_for("write_code", "write python code to sort a list").steps[0].agent == "NEXUS"
    assert plan_for("run_code", "run this python code: print(1)").steps[0].agent == "NEXUS"
    assert plan_for("data_analysis", "analyse this data").steps[0].agent == "QUANTUM"
    assert plan_for("scheduling", "remind me at 6pm").steps[0].agent == "CHRONOS"


def test_planning_multi_step_routes_each_step_to_its_specialist():
    plan = plan_for(
        "general",
        "research solar panels then write python code to compare prices "
        "then remind me tomorrow to buy them",
    )
    assert len(plan.steps) == 3
    assert plan.steps[0].agent == "ORION"   # research
    assert plan.steps[1].agent == "NEXUS"   # write python code
    assert plan.steps[2].agent == "CHRONOS"  # remind me
    assert plan.steps[1].depends_on == [0]
    assert plan.steps[2].depends_on == [1]


def test_planning_agent_override_runs_every_step_under_that_agent():
    plan = plan_for("research", "research black holes then write a summary", agent="pixel")
    assert [step.agent for step in plan.steps] == ["PIXEL", "PIXEL"]
    assert plan_for("question", "hello?", agent="QUANTUM").steps[0].agent == "QUANTUM"
    with pytest.raises(ValueError, match="Unknown agent"):
        plan_for("question", "hello?", agent="DANIAL")


def test_brain_chat_agent_override_and_unknown_agent():
    brain = CoreBrain(providers=[MockProvider()], sleep_fn=lambda s: None)
    result = brain.chat("What is the capital of France?", agent="NEXUS")
    assert result.plan.steps[0].agent == "NEXUS"
    assert "Paris" in result.answer
    with pytest.raises(BrainError, match="Unknown agent"):
        brain.chat("hello", agent="DANIAL")


# --- Personas can do every task directly -----------------------------------

def test_personas_perform_every_task_directly():
    """Plan §3: UNIQUE/UNICA can perform every task directly — the brain
    already does the work itself (tools + provider), agents are a
    coordination layer, never a gate. Verified here: both personas'
    system prompts state it, both coordinate all seven agents, and a
    turn under EITHER persona answers without delegating."""
    for persona in list_personas():
        assert "perform every task directly" in persona.system_prompt
        assert list(persona.coordinated_agents) == list(AGENT_NAMES)
    brain = CoreBrain(providers=[MockProvider()], sleep_fn=lambda s: None)
    for name in ("unica", "unique"):
        result = brain.chat("What is the capital of France?", persona=name)
        assert result.persona == name
        assert "Paris" in result.answer


def test_persona_delegation_interface_still_validates_agents():
    unica = get_persona("unica")
    delegation = unica.delegate("NEXUS", "write python code to sort a list")
    assert delegation.agent_name == "NEXUS"
    assert delegation.persona == "unica"
    assert delegation.status == "pending"
    with pytest.raises(ValueError, match="Unknown agent"):
        unica.delegate("DANIAL", "hello")
