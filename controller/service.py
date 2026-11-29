"""Central Agent Controller (Master Plan 2 v3, Phase 5, §5 + supplement
§1/§4/§6).

The Controller is the ONE entry point for multi-agent work. It does
not re-implement distribution — it coordinates the Plan 1 machinery
that already does it, and adds the v3 §5 duties on top:

- **Task distribution** — a request is understood (Core Brain intent
  classification), decomposed into steps (``core_brain.planning``),
  and run by :class:`task_engine.engine.TaskEngine`, which assigns by
  workload, retries a failed subtask once with a different agent, and
  combines the results into one final answer.
- **Agent selection** — the routing table (capability / intent →
  specialist agent → the Phase 13 permission that step needs) is
  exposed, testable, and read from the single source of truth
  (``agents.roster``), never a second copy.
- **Progress tracking** — every task's progress (done / total /
  percent, per-subtask status and attempts) is persisted on the
  ``distributed_tasks`` / ``agent_tasks`` rows and visible through
  the API at any time.
- **Bounded retry** — ``MAX_RETRIES = 1``: a failed subtask is
  retried exactly once, with a DIFFERENT agent (never back to the one
  that failed). After that the subtask fails honestly, naming both
  agents and both errors. The limit is stated in every task response
  (``retry_limit``) and enforced by the engine, not by convention.
- **Load balancing** — the engine picks the least-loaded capable
  agent per step (live open-task counts from the database), and never
  picks a paused/stopped agent (Phase 5 lifecycle control).
- **Result verification** — before a result is delivered, the
  Controller verifies it: every subtask has a real (non-empty)
  result, no subtask exceeded the retry limit, and the combined
  answer contains every finished subtask. A task that is not fully
  verified says so plainly (``verification.verified == false`` with
  the failing checks named) instead of being presented as complete.
- **Unified result** — the combined answer goes back to the calling
  persona (UNIQUE/UNICA) as ONE answer, with each part labelled by
  the agent that produced it.
- **One agent's failure never stops the system** — a failed subtask
  is reassigned, a failed dependency is skipped honestly, and the
  parent finishes ``partially_failed`` with the finished parts still
  delivered. Other tasks and agents are untouched.
- **Phase 6 (Master Plan 2 v3, §6): live browser workspaces** — the
  Controller is constructed with the app's workspace manager, which
  it threads into the task engine: a web subtask (``web_search`` /
  ``research``) appends the agent's REAL live workspace search
  results to its result, so the combined answer carries real
  result titles/URLs. A workspace failure is recorded honestly and
  never fakes the subtask's ``done`` state.
- **Cooperation + handoff trace** — every handoff (manual reassign
  and automatic retry-reassign) is written to the audit log with
  from → to agents and the reason, and is readable through
  :meth:`AgentController.handoffs` and
  ``GET /api/v1/controller/handoffs``.
- **Restart restore** — :func:`restore_interrupted_tasks` repairs
  exactly what a restart interrupted (see below); it runs at app
  startup for every user and on demand at
  ``POST /api/v1/controller/restore``.

Restart restore — READ THIS HONESTLY
--------------------------------------
Execution is synchronous: a ``running`` row only exists while its API
call is executing. A ``running`` row found after a restart therefore
means the process died mid-run — the work did NOT finish. Restore
marks those rows ``failed`` with the honest reason ("Interrupted by
restart — the task did not finish"), recomputes each interrupted
parent's status from its subtasks (rebuilding the combined answer
from the finished parts when any finished), and LEAVES
``pending``/``reassigned`` rows open — that work is still owed and
resumable, and restore never silently re-runs or fabricates it.
"""

from __future__ import annotations

import json
import os
import re

from sqlalchemy.orm import Session as SASession

from agents.roster import (
    AGENT_FOR_CAPABILITY,
    AGENT_FOR_INTENT,
    AGENT_NAMES,
    CAPABILITIES,
    CAPABILITY_LABELS,
)
from core_brain import intent as intent_module
from core_brain.planning import plan_for
from database.models import AgentTask, AuditLog, DistributedTask
from security.audit import write_audit_log
from security.permissions import CAPABILITY_PERMISSION
from task_engine.engine import (
    MAX_RETRIES as ENGINE_MAX_RETRIES,
    DistributedTaskNotFound,
    EngineLockedError,
    EngineValidationError,
    TaskEngine,
    distributed_task_to_dict,
)

# Bounded retry, stated (v3 §5): one reassignment to a different agent
# after a failure — two attempts per subtask at most. Mirrors the
# engine's limit; the two must never drift apart (asserted in tests).
MAX_RETRIES = ENGINE_MAX_RETRIES
MAX_ATTEMPTS_PER_SUBTASK = MAX_RETRIES + 1

AUDIT_RESTORE = "controller.restore"

# "Task 12 reassigned from NEXUS to ORION." / "Subtask 34 reassigned
# from ORION to NOVA after failure: <reason>"
_REASSIGN_TASK = re.compile(r"Task (\d+) reassigned from (\w+) to (\w+)")
_REASSIGN_SUBTASK = re.compile(
    r"Subtask (\d+) reassigned from (\w+) to (\w+) after failure: (.*)"
)

HANDOFF_EVENTS = ("agent.task_reassign", "task_engine.subtask_reassign")


class ControllerError(ValueError):
    """A Controller operation failed (message is safe to show)."""


class ControllerValidationError(ControllerError):
    """The caller's input is invalid (empty request, bad persona…)."""


class ControllerNotFound(ControllerError):
    """The requested controller task does not exist (for this user)."""


def _iso(value) -> str | None:
    if value is None:
        return None
    from datetime import timezone as _tz

    if value.tzinfo is None:
        value = value.replace(tzinfo=_tz.utc)
    return value.isoformat()


def routing_table() -> dict:
    """The Controller's routing table: every intent and capability →
    its specialist agent and the permission that step needs. Read from
    the roster + permission map — one source of truth."""
    routes = []
    for intent, agent in sorted(AGENT_FOR_INTENT.items()):
        if agent not in AGENT_NAMES:
            # A greeting routes to a persona, not an agent.
            routes.append(
                {
                    "intent": intent,
                    "capability": None,
                    "agent": agent,
                    "permission": None,
                    "note": "Answered by the persona directly, not an agent.",
                }
            )
            continue
        capability = next(
            cap for cap, lead in AGENT_FOR_CAPABILITY.items() if lead == agent
        ) if agent in AGENT_FOR_CAPABILITY.values() else None
        routes.append(
            {
                "intent": intent,
                "capability": capability,
                "agent": agent,
                "permission": (
                    CAPABILITY_PERMISSION[capability] if capability else None
                ),
                "note": None,
            }
        )
    capabilities = [
        {
            "capability": capability,
            "label": CAPABILITY_LABELS[capability],
            "agent": AGENT_FOR_CAPABILITY[capability],
            "permission": CAPABILITY_PERMISSION[capability],
        }
        for capability in CAPABILITIES
    ]
    return {
        "retry_limit": MAX_RETRIES,
        "max_attempts_per_subtask": MAX_ATTEMPTS_PER_SUBTASK,
        "routes": routes,
        "capabilities": capabilities,
    }


def verify_task(parent: DistributedTask, subtasks: list[AgentTask]) -> dict:
    """Verify a finished distributed task before delivery.

    Checks (each named, each with a pass/fail + detail):
    1. every subtask finished with a real (non-empty) result, or its
       failure is named honestly in its result;
    2. no subtask exceeded the retry limit (attempts ≤ 2);
    3. the combined answer contains every finished subtask (by agent);
    4. the parent status matches the subtask states.
    ``verified`` is True only when every check passes.
    """
    checks: list[dict] = []
    empty_done = [
        row.id for row in subtasks
        if row.status == "done" and not (row.result or "").strip()
    ]
    checks.append(
        {
            "name": "subtasks_have_results",
            "passed": not empty_done,
            "detail": (
                "Every finished subtask has a non-empty result."
                if not empty_done
                else f"Finished subtasks with an empty result: {empty_done}."
            ),
        }
    )
    over_limit = [row.id for row in subtasks if (row.attempts or 0) > MAX_ATTEMPTS_PER_SUBTASK]
    checks.append(
        {
            "name": "retry_limit_respected",
            "passed": not over_limit,
            "detail": (
                f"No subtask ran more than {MAX_ATTEMPTS_PER_SUBTASK} attempt(s)."
                if not over_limit
                else f"Subtasks over the retry limit: {over_limit}."
            ),
        }
    )
    combined = parent.combined_answer or ""
    missing = [
        row.agent_name
        for row in subtasks
        if row.status == "done" and f"[{row.agent_name}]" not in combined
    ]
    checks.append(
        {
            "name": "combined_answer_complete",
            "passed": not missing,
            "detail": (
                "The combined answer contains every finished subtask."
                if not missing
                else f"Finished subtasks missing from the combined answer: {missing}."
            ),
        }
    )
    done = sum(1 for row in subtasks if row.status == "done")
    failed = [row.id for row in subtasks if row.status == "failed"]
    checks.append(
        {
            "name": "no_failed_subtasks",
            "passed": not failed,
            "detail": (
                "Every subtask finished."
                if not failed
                else f"Failed subtasks: {failed} — their failures are "
                "named in the combined answer, not hidden, and the "
                "delivered result is therefore incomplete."
            ),
        }
    )
    expected = (
        "done" if done == len(subtasks)
        else "partially_failed" if done > 0
        else "failed"
    ) if subtasks else "failed"
    checks.append(
        {
            "name": "parent_status_matches_subtasks",
            "passed": parent.status == expected,
            "detail": (
                f"Parent status {parent.status!r} matches "
                f"{done}/{len(subtasks)} subtasks done."
                if parent.status == expected
                else f"Parent status is {parent.status!r} but {done}/"
                f"{len(subtasks)} subtasks are done (expected {expected!r})."
            ),
        }
    )
    return {
        "verified": all(check["passed"] for check in checks),
        "checks": checks,
    }


def restore_interrupted_tasks(db: SASession, user_id: int) -> dict:
    """Repair exactly what a restart interrupted (see module docstring).

    - ``running`` agent-task rows → ``failed`` ("Interrupted by
      restart — the task did not finish. It can be re-run.").
    - ``running`` distributed parents → recomputed from their
      subtasks; the combined answer is rebuilt from the finished
      parts when any finished, so nothing finished is lost and
      nothing unfinished is claimed.
    - ``pending`` / ``reassigned`` rows are left open (still owed).
    Returns the counts; audited as ``controller.restore``.
    """
    running_rows = (
        db.query(AgentTask)
        .filter(AgentTask.user_id == user_id, AgentTask.status == "running")
        .all()
    )
    for row in running_rows:
        row.status = "failed"
        note = (
            "Interrupted by restart — the task did not finish. "
            "It can be re-run by the owner."
        )
        row.result = ((row.result or "") + "\n" + note).strip()[:2000]
    running_parents = (
        db.query(DistributedTask)
        .filter(DistributedTask.user_id == user_id, DistributedTask.status == "running")
        .all()
    )
    recomputed = 0
    for parent in running_parents:
        subtasks = (
            db.query(AgentTask)
            .filter(
                AgentTask.user_id == user_id,
                AgentTask.distributed_task_id == parent.id,
            )
            .order_by(AgentTask.step_index, AgentTask.id)
            .all()
        )
        done = sum(1 for row in subtasks if row.status == "done")
        if done == len(subtasks) and subtasks:
            parent.status = "done"
        elif done > 0:
            parent.status = "partially_failed"
        else:
            parent.status = "failed"
        if not (parent.combined_answer or "").strip():
            parent.combined_answer = TaskEngine._combine_answer(parent, subtasks)
            if not (parent.combined_answer or "").strip():
                parent.combined_answer = (
                    f"Interrupted by restart: {done}/{len(subtasks)} "
                    "subtasks finished; no combined answer was produced."
                )
        recomputed += 1
    open_left = (
        db.query(AgentTask)
        .filter(
            AgentTask.user_id == user_id,
            AgentTask.status.in_(["pending", "reassigned"]),
        )
        .count()
    )
    db.commit()
    write_audit_log(
        db,
        AUDIT_RESTORE,
        user_id=user_id,
        detail=(
            f"Restart restore: {len(running_rows)} interrupted task(s) "
            f"marked failed, {recomputed} distributed task(s) "
            f"recomputed, {open_left} open task(s) left for resumption."
        ),
    )
    return {
        "interrupted_tasks_failed": len(running_rows),
        "parents_recomputed": recomputed,
        "open_tasks_left": open_left,
    }


class AgentController:
    """The Central Agent Controller, for one user."""

    def __init__(
        self,
        db: SASession,
        user_id: int,
        brain=None,
        settings=None,
        workspace_manager=None,
    ) -> None:
        self.db = db
        self.user_id = user_id
        self._brain = brain
        self._settings = settings
        # Phase 6 (v3 §6): the workspace manager is threaded into the
        # engine, so a Controller web subtask carries the real live
        # workspace search results in its combined answer. Without
        # one, the Controller runs exactly as in Phase 5 (brain only).
        self._workspace_manager = workspace_manager
        self._engine = TaskEngine(
            db,
            user_id,
            brain=brain,
            settings=settings,
            workspace_manager=workspace_manager,
        )

    # -- routing ------------------------------------------------------------

    def routing(self) -> dict:
        """The routing table (capability/intent → agent → permission)
        plus the stated retry limit."""
        return routing_table()

    def decompose(self, request: str) -> dict:
        """Understand + decompose a request WITHOUT running it: the
        Core Brain classifies the intent and splits it into steps,
        each routed to its specialist with its dependencies. This is
        the supplement §1 entry point — the same plan the engine runs
        when the task is submitted."""
        request = (request or "").strip()
        if not request:
            raise ControllerValidationError("Request must not be empty.")
        if len(request) > 10000:
            raise ControllerValidationError("Request must be at most 10000 characters.")
        brain = self._get_brain()
        intent = intent_module.classify(request, brain.primary_provider)
        plan = plan_for(intent, request)
        return {
            "request": request,
            "intent": intent,
            "steps": [
                {
                    "index": i,
                    "title": step.title,
                    "agent": step.agent,
                    "depends_on": list(step.depends_on),
                    "tool": step.tool,
                }
                for i, step in enumerate(plan.steps)
            ],
        }

    # -- tasks --------------------------------------------------------------

    def submit(self, request: str, persona: str = "unica") -> dict:
        """Submit a request to the Controller: decompose, distribute,
        run (bounded retry, load-balanced), verify, and return the
        unified result. The routing decides the agents — an explicit
        agent override is NOT a Controller parameter (run one agent
        directly via ``POST /api/agents/{name}/task``)."""
        request = (request or "").strip()
        if not request:
            raise ControllerValidationError("Request must not be empty.")
        parent = self._engine.distribute(request, persona=persona, is_owner=True)
        return self.task_to_dict(parent)

    def get_task(self, task_id: int) -> dict:
        try:
            parent = self._engine.get_distributed_task(task_id)
        except DistributedTaskNotFound as exc:
            raise ControllerNotFound(str(exc)) from exc
        return self.task_to_dict(parent)

    def list_tasks(self, limit: int = 50) -> list[dict]:
        return [
            self.task_to_dict(row)
            for row in self._engine.list_distributed_tasks(limit=limit)
        ]

    def task_to_dict(self, parent: DistributedTask) -> dict:
        """The public shape of a controller task: the distributed task
        + its plan steps + progress + result verification + the
        handoffs that happened on it + the stated retry limit."""
        subtasks = self._engine.subtasks_for(parent.id)
        base = distributed_task_to_dict(parent, subtasks)
        base["plan"] = [
            {
                "index": row.step_index,
                "title": row.title,
                "agent": row.agent_name,
                "depends_on": json.loads(row.depends_on or "[]"),
                "status": row.status,
            }
            for row in sorted(
                subtasks, key=lambda r: (r.step_index if r.step_index is not None else 0)
            )
        ]
        base["verification"] = verify_task(parent, subtasks)
        base["handoffs"] = self.handoffs(task_id=parent.id)
        base["retry_limit"] = MAX_RETRIES
        base["max_attempts_per_subtask"] = MAX_ATTEMPTS_PER_SUBTASK
        return base

    # -- handoffs -----------------------------------------------------------

    def handoffs(self, task_id: int | None = None, limit: int = 50) -> list[dict]:
        """The handoff trace: every task/subtask move between agents,
        from the audit log (the persisted cooperation history).
        ``task_id`` matches either a distributed-task id or an
        agent-task id. Newest first."""
        query = (
            self.db.query(AuditLog)
            .filter(
                AuditLog.user_id == self.user_id,
                AuditLog.event.in_(list(HANDOFF_EVENTS)),
            )
            .order_by(AuditLog.id.desc())
            .limit(max(1, min(limit, 200)))
        )
        out: list[dict] = []
        for row in query.all():
            detail = row.detail or ""
            parsed = self._parse_handoff(row, detail)
            if parsed is None:
                continue
            if task_id is not None and task_id not in (
                parsed["task_id"],
                parsed["distributed_task_id"],
            ):
                continue
            out.append(parsed)
        return out

    def _parse_handoff(self, row: AuditLog, detail: str) -> dict | None:
        """One audit row → a handoff entry, or None when the detail
        does not match the known shapes."""
        match = _REASSIGN_SUBTASK.search(detail)
        if match:
            subtask_id = int(match.group(1))
            reason = (match.group(4) or "").strip()
            distributed_id = self._distributed_id_for(subtask_id)
            return {
                "id": row.id,
                "event": row.event,
                "task_id": subtask_id,
                "distributed_task_id": distributed_id,
                "from_agent": match.group(2),
                "to_agent": match.group(3),
                "reason": reason,
                "detail": detail,
                "created_at": _iso(row.created_at),
            }
        match = _REASSIGN_TASK.search(detail)
        if match:
            task_id = int(match.group(1))
            return {
                "id": row.id,
                "event": row.event,
                "task_id": task_id,
                "distributed_task_id": self._distributed_id_for(task_id),
                "from_agent": match.group(2),
                "to_agent": match.group(3),
                "reason": "Manual reassign by the owner.",
                "detail": detail,
                "created_at": _iso(row.created_at),
            }
        return None

    def _distributed_id_for(self, agent_task_id: int) -> int | None:
        row = (
            self.db.query(AgentTask)
            .filter(
                AgentTask.id == agent_task_id,
                AgentTask.user_id == self.user_id,
            )
            .first()
        )
        return row.distributed_task_id if row is not None else None

    # -- restore ------------------------------------------------------------

    def restore(self) -> dict:
        """Restore this user's persisted task state after a restart."""
        return restore_interrupted_tasks(self.db, self.user_id)

    # -- brain --------------------------------------------------------------

    def _get_brain(self):
        """The injected brain, or one built from the provider chain
        (same pattern as the engine and the agent service)."""
        if self._brain is not None:
            return self._brain
        from config.settings import get_settings
        from core_brain.brain import CoreBrain
        from core_brain.providers import provider_chain

        settings = self._settings or get_settings()
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self._brain = CoreBrain(
            providers=provider_chain(settings),
            settings=settings,
            documents_base_dir=repo_root,
        )
        return self._brain


# Re-exported so API/service layers map engine errors without importing
# the engine themselves.
__all__ = [
    "AgentController",
    "ControllerError",
    "ControllerNotFound",
    "ControllerValidationError",
    "HANDOFF_EVENTS",
    "MAX_ATTEMPTS_PER_SUBTASK",
    "MAX_RETRIES",
    "restore_interrupted_tasks",
    "routing_table",
    "verify_task",
    "EngineLockedError",
    "EngineValidationError",
]
