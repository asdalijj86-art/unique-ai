"""Per-agent lifecycle control (Master Plan 2 v3, Phase 5, §4/§5 +
supplement §4 — System Control).

Every agent has a lifecycle state the OWNER controls — the agents
themselves can never change it (supplement §4; Plan 1 Phase 13 rule
"agents can never change their own permissions", preserved by
amendments §C V3-9, extended here to lifecycle state):

- ``running`` — the agent takes work (the default; a fresh install
  has every agent running).
- ``paused`` — the agent takes no new work; open work stays open and
  resumes when the agent is resumed/started.
- ``stopped`` — the agent takes no new work and is fully halted; it
  only runs again after the owner explicitly starts it.

State is stored in the ``preferences`` table (``agents.<NAME>.state``),
so it survives a backend restart — a restart never silently
restarts a stopped agent or unpauses a paused one. Every change is
audited (``agent.started`` / ``agent.paused`` / ``agent.resumed`` /
``agent.stopped``).

Enforcement lives in exactly two places, both of which read this
module (never a second copy of the rule):

- :mod:`agents.service` — ``_check_agent_allowed`` refuses a new
  task for a paused/stopped agent (409 at the API layer).
- :mod:`task_engine.engine` — ``_pick_agent`` never assigns a step
  to a paused/stopped agent, so the Controller's load balancing only
  ever spreads work over agents that are actually running.

The Global Emergency Stop (``POST /api/security/emergency-stop``)
calls :func:`stop_all_agents` — stopping every agent is part of
stopping everything, and the stopped states persist after unlock
until the owner starts an agent again.
"""

from __future__ import annotations

from sqlalchemy.orm import Session as SASession

from agents.roster import AGENT_NAMES, normalize_agent_name
from database.models import Preference
from security.audit import write_audit_log

# Lifecycle states. "running" is the default (no stored row = running).
AGENT_STATES: tuple[str, ...] = ("running", "paused", "stopped")

_KEY_PREFIX = "agents."
_KEY_SUFFIX = ".state"

AUDIT_STARTED = "agent.started"
AUDIT_PAUSED = "agent.paused"
AUDIT_RESUMED = "agent.resumed"
AUDIT_STOPPED = "agent.stopped"

# action -> states it may start from. Anything else is a 409.
_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "start": frozenset({"paused", "stopped"}),
    "pause": frozenset({"running"}),
    "resume": frozenset({"paused"}),
    "stop": frozenset({"running", "paused"}),
}

_ACTION_TARGET_STATE: dict[str, str] = {
    "start": "running",
    "pause": "paused",
    "resume": "running",
    "stop": "stopped",
}

_ACTION_AUDIT_EVENT: dict[str, str] = {
    "start": AUDIT_STARTED,
    "pause": AUDIT_PAUSED,
    "resume": AUDIT_RESUMED,
    "stop": AUDIT_STOPPED,
}


class AgentControlError(ValueError):
    """A lifecycle operation failed (message is safe to show)."""


class AgentControlTransitionError(AgentControlError):
    """The requested transition is not allowed from the current state.
    Maps to HTTP 409 at the API layer."""


class AgentNotRunnable(AgentControlError):
    """Work was given to a paused/stopped agent. Maps to HTTP 409 at
    the API layer (the agent is not broken — it is deliberately halted
    by the owner)."""


def _key(agent_name: str) -> str:
    return f"{_KEY_PREFIX}{agent_name}{_KEY_SUFFIX}"


def _read_state(db: SASession, user_id: int, agent_name: str) -> str:
    row = (
        db.query(Preference)
        .filter(Preference.user_id == user_id, Preference.key == _key(agent_name))
        .first()
    )
    value = (row.value or "").strip().lower() if row is not None else ""
    return value if value in AGENT_STATES else "running"


def _write_state(db: SASession, user_id: int, agent_name: str, state: str) -> None:
    row = (
        db.query(Preference)
        .filter(Preference.user_id == user_id, Preference.key == _key(agent_name))
        .first()
    )
    if row is None:
        db.add(Preference(user_id=user_id, key=_key(agent_name), value=state))
    else:
        row.value = state


def get_agent_state(db: SASession, user_id: int, agent_name: str) -> str:
    """One agent's lifecycle state (``running`` when nothing is stored)."""
    return _read_state(db, user_id, normalize_agent_name(agent_name))


def agent_states(db: SASession, user_id: int) -> dict[str, str]:
    """All seven agents' lifecycle states, in roster order."""
    return {name: _read_state(db, user_id, name) for name in AGENT_NAMES}


def is_agent_runnable(db: SASession, user_id: int, agent_name: str) -> bool:
    """True only when the agent is ``running``."""
    return get_agent_state(db, user_id, agent_name) == "running"


def runnable_agents(db: SASession, user_id: int) -> list[str]:
    """The agents that may take work right now, in roster order."""
    return [name for name in AGENT_NAMES if is_agent_runnable(db, user_id, name)]


def require_agent_runnable(db: SASession, user_id: int, agent_name: str) -> None:
    """Raise :class:`AgentNotRunnable` unless the agent is running."""
    agent = normalize_agent_name(agent_name)
    state = _read_state(db, user_id, agent)
    if state != "running":
        raise AgentNotRunnable(
            f"Agent {agent} is {state}. Start it from the Agents panel "
            "before giving it work."
        )


def set_agent_state(
    db: SASession,
    user_id: int,
    agent_name: str,
    action: str,
    by: str = "owner",
    ip_address: str | None = None,
) -> dict:
    """Apply one lifecycle action (``start`` / ``pause`` / ``resume`` /
    ``stop``) to one agent.

    Returns ``{"name", "previous_state", "state"}``. An action the
    current state does not allow raises
    :class:`AgentControlTransitionError` and changes NOTHING. The
    change is audited with the from → to states.
    """
    agent = normalize_agent_name(agent_name)
    action = (action or "").strip().lower()
    if action not in _ALLOWED_TRANSITIONS:
        raise AgentControlError(
            f"Unknown lifecycle action {action!r}. Actions: "
            + ", ".join(sorted(_ALLOWED_TRANSITIONS))
            + "."
        )
    current = _read_state(db, user_id, agent)
    if current not in _ALLOWED_TRANSITIONS[action]:
        raise AgentControlTransitionError(
            f"Cannot {action} agent {agent} while it is {current}."
        )
    target = _ACTION_TARGET_STATE[action]
    _write_state(db, user_id, agent, target)
    db.commit()
    write_audit_log(
        db,
        _ACTION_AUDIT_EVENT[action],
        user_id=user_id,
        detail=f"Agent {agent} {action}: {current} → {target} (by {by}).",
        ip_address=ip_address,
    )
    return {"name": agent, "previous_state": current, "state": target}


def stop_all_agents(
    db: SASession,
    user_id: int,
    by: str = "owner",
    ip_address: str | None = None,
) -> list[str]:
    """Stop every agent that is not already stopped (the Global
    Emergency Stop path). Returns the agents that were stopped by this
    call; already-stopped agents are left alone and not re-audited."""
    stopped: list[str] = []
    for name in AGENT_NAMES:
        if _read_state(db, user_id, name) == "stopped":
            continue
        previous = _read_state(db, user_id, name)
        _write_state(db, user_id, name, "stopped")
        stopped.append(name)
        write_audit_log(
            db,
            AUDIT_STOPPED,
            user_id=user_id,
            detail=(
                f"Agent {name} stop: {previous} → stopped (by {by}; "
                "global emergency stop)."
            ),
            ip_address=ip_address,
        )
    if stopped:
        db.commit()
    return stopped
