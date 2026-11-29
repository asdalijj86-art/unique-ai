"""UNIQUE AI agents package (Master Plan 1, Phase 6, plan §3).

The seven fully capable agents — ORION, NOVA, PIXEL, ATLAS, NEXUS,
QUANTUM, CHRONOS. Names are default specialties, not restrictions:
every agent exposes the same seven capabilities through the shared
tool registry and the Core Brain, cooperates through task reassignment,
and is coordinated by UNIQUE and UNICA.

- :mod:`agents.roster` — the roster, capabilities, default routing.
- :mod:`agents.service` — dispatch, execution, status/workload,
  history, reassign (handoff).
- :mod:`agents.control` — per-agent lifecycle state (Master Plan 2
  v3, Phase 5): start / pause / resume / stop, persisted, owner-only.
- :mod:`agents.tool_registry` — the permission-checked tool surface
  (supplement §5): the shared tools with permission, timeout, audit.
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
from agents.control import (
    AGENT_STATES,
    AUDIT_PAUSED,
    AUDIT_RESUMED,
    AUDIT_STARTED,
    AUDIT_STOPPED,
    AgentControlError,
    AgentControlTransitionError,
    AgentNotRunnable,
    agent_states,
    get_agent_state,
    is_agent_runnable,
    require_agent_runnable,
    runnable_agents,
    set_agent_state,
    stop_all_agents,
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
from agents.tool_registry import (
    AUDIT_TOOL_CALL,
    AUDIT_TOOL_DENIED,
    AUDIT_TOOL_FAILED,
    AUDIT_TOOL_TIMEOUT,
    PermissionCheckedToolRegistry,
    ToolCallFailed,
    ToolEntry,
    ToolNotFound,
    ToolPermissionDenied,
    ToolRegistryError,
    ToolTimeout,
    get_tool_entry,
    list_tool_entries,
)

__all__ = [
    "AGENT_FOR_CAPABILITY",
    "AGENT_FOR_INTENT",
    "AGENT_NAMES",
    "AGENT_STATES",
    "AUDIT_PAUSED",
    "AUDIT_RESUMED",
    "AUDIT_STARTED",
    "AUDIT_STOPPED",
    "AUDIT_TOOL_CALL",
    "AUDIT_TOOL_DENIED",
    "AUDIT_TOOL_FAILED",
    "AUDIT_TOOL_TIMEOUT",
    "CAPABILITIES",
    "CAPABILITY_LABELS",
    "AUDIT_TASK_COMPLETE",
    "AUDIT_TASK_CREATE",
    "AUDIT_TASK_FAIL",
    "AUDIT_TASK_REASSIGN",
    "OPEN_STATUSES",
    "AgentControlError",
    "AgentControlTransitionError",
    "AgentDefinition",
    "AgentError",
    "AgentNotFound",
    "AgentNotRunnable",
    "AgentService",
    "AgentValidationError",
    "PermissionCheckedToolRegistry",
    "ToolCallFailed",
    "ToolEntry",
    "ToolNotFound",
    "ToolPermissionDenied",
    "ToolRegistryError",
    "ToolTimeout",
    "UnknownAgentError",
    "UnknownCapabilityError",
    "agent_for_capability",
    "agent_for_intent",
    "agent_states",
    "get_agent",
    "get_agent_state",
    "get_tool_entry",
    "is_agent_runnable",
    "is_valid_agent",
    "list_agents",
    "list_tool_entries",
    "normalize_agent_name",
    "normalize_capability",
    "require_agent_runnable",
    "runnable_agents",
    "set_agent_state",
    "stop_all_agents",
    "task_to_dict",
]
