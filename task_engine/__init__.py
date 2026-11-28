"""UNIQUE AI task_engine package (Master Plan 1, Phase 7, plan §4).

The central task distribution engine: understand a request, divide
complex work into subtasks with dependencies, assign by availability
and workload, reassign failed subtasks to another agent, combine the
results into one final answer, and show which agent does which task.
See :mod:`task_engine.engine` and ``documentation/task-engine.md``.

Execution is synchronous inside the ``distribute`` call — there is no
background worker yet (stated honestly in the engine module docstring).
"""

from __future__ import annotations

from task_engine.engine import (
    AUDIT_COMPLETE,
    AUDIT_DISTRIBUTE,
    AUDIT_SUBTASK_COMPLETE,
    AUDIT_SUBTASK_FAIL,
    AUDIT_SUBTASK_REASSIGN,
    MAX_REQUEST_CHARS,
    MAX_RETRIES,
    DistributedTaskNotFound,
    EngineValidationError,
    TaskEngine,
    TaskEngineError,
    distributed_task_to_dict,
    progress_for,
    subtask_to_dict,
)

__all__ = [
    "AUDIT_COMPLETE",
    "AUDIT_DISTRIBUTE",
    "AUDIT_SUBTASK_COMPLETE",
    "AUDIT_SUBTASK_FAIL",
    "AUDIT_SUBTASK_REASSIGN",
    "MAX_REQUEST_CHARS",
    "MAX_RETRIES",
    "DistributedTaskNotFound",
    "EngineValidationError",
    "TaskEngine",
    "TaskEngineError",
    "distributed_task_to_dict",
    "progress_for",
    "subtask_to_dict",
]
