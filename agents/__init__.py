"""UNIQUE AI agents package (Master Plan 1, Phase 6, plan §3).

The seven fully capable agents — ORION, NOVA, PIXEL, ATLAS, NEXUS,
QUANTUM, CHRONOS. Names are default specialties, not restrictions:
every agent exposes the same seven capabilities through the shared
tool registry and the Core Brain, cooperates through task reassignment,
and is coordinated by UNIQUE and UNICA.

- :mod:`agents.roster` — the roster, capabilities, default routing.
- :mod:`agents.service` — dispatch, execution, status/workload,
  history, reassign (handoff).
"""

from __future__ import annotations

from agents.roster import (
    AGENT_FOR_CAPABILITY,
    AGENT_FOR_INTENT,
    AGENT_NAMES,
    CAPABILITIES,
    CAPABILITY_LABELS,
    AgentDefinition,
    UnknownAgentError,
    UnknownCapabilityError,
    agent_for_capability,
    agent_for_intent,
    get_agent,
    is_valid_agent,
    list_agents,
    normalize_agent_name,
    normalize_capability,
)
from agents.service import (
    AUDIT_TASK_COMPLETE,
    AUDIT_TASK_CREATE,
    AUDIT_TASK_FAIL,
    AUDIT_TASK_REASSIGN,
    OPEN_STATUSES,
    AgentError,
    AgentNotFound,
    AgentService,
    AgentValidationError,
    task_to_dict,
)

__all__ = [
    "AGENT_FOR_CAPABILITY",
    "AGENT_FOR_INTENT",
    "AGENT_NAMES",
    "CAPABILITIES",
    "CAPABILITY_LABELS",
    "AUDIT_TASK_COMPLETE",
    "AUDIT_TASK_CREATE",
    "AUDIT_TASK_FAIL",
    "AUDIT_TASK_REASSIGN",
    "OPEN_STATUSES",
    "AgentDefinition",
    "AgentError",
    "AgentNotFound",
    "AgentService",
    "AgentValidationError",
    "UnknownAgentError",
    "UnknownCapabilityError",
    "agent_for_capability",
    "agent_for_intent",
    "get_agent",
    "is_valid_agent",
    "list_agents",
    "normalize_agent_name",
    "normalize_capability",
    "task_to_dict",
]
