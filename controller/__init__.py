"""Central Agent Controller (Master Plan 2 v3, Phase 5, §5).

The one entry point for multi-agent work: task distribution, agent
selection (routing table), progress tracking, bounded retry,
reassignment, load balancing, result verification and the unified
result back to the calling persona (UNIQUE/UNICA) — built on the
Plan 1 task engine, agent service and Core Brain, not beside them.

- :mod:`controller.service` — :class:`AgentController`, the routing
  table, result verification and restart restore.
"""

from __future__ import annotations

from controller.service import (
    MAX_ATTEMPTS_PER_SUBTASK,
    MAX_RETRIES,
    AgentController,
    ControllerError,
    ControllerNotFound,
    ControllerValidationError,
    restore_interrupted_tasks,
    routing_table,
    verify_task,
)

__all__ = [
    "MAX_ATTEMPTS_PER_SUBTASK",
    "MAX_RETRIES",
    "AgentController",
    "ControllerError",
    "ControllerNotFound",
    "ControllerValidationError",
    "restore_interrupted_tasks",
    "routing_table",
    "verify_task",
]
