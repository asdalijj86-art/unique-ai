"""Central task distribution engine (Master Plan 1, Phase 7, plan §4).

Takes a user request and:

1. **Understands it** — the Core Brain classifies the request
   (``core_brain/intent.py``) and plans it (``core_brain/planning.py``:
   one step for a simple request, one step per part with ``depends_on``
   chaining for a multi-part request, each step routed to its
   specialist by default).
2. **Divides complex work into subtasks with dependencies** — a step
   runs only after every step in its ``depends_on`` list is ``done``.
   A step whose dependency failed is marked ``failed`` itself with an
   honest "skipped: dependency failed" result — it is never run on
   missing input, and no result is fabricated for it.
3. **Assigns by availability and workload** — the specialist leads a
   step when it is free (or is still the least-loaded agent); a busy
   specialist's step goes to the least-loaded capable agent. Every
   agent can do everything (plan §3), so "capable" is every agent;
   ties are broken in roster order with the specialist preferred.
   Workload is the live count of open ``agent_tasks`` rows
   (``pending`` / ``running`` / ``reassigned``) per agent, read from
   SQLite through ``AgentService.open_task_count`` — never from memory.
4. **Lets agents help one another** — a failed subtask is handed to
   another agent (see 6), with its full context travelling on the row.
5. **Tracks progress + dependencies** — every subtask is a persisted
   ``agent_tasks`` row with a real status transition
   ``pending`` → ``running`` → ``done`` / ``failed`` (``reassigned``
   in between when it moves agent); overall progress is
   ``done / total`` on the parent ``DistributedTask`` row.
6. **Reassigns failed subtasks** — on failure the subtask is retried
   ONCE with a different agent (the least-loaded agent other than the
   one that failed). If that also fails, the subtask is marked
   ``failed`` honestly, with both failures named in its result — never
   a fabricated answer.
7. **Combines results into one final answer** — the parent row's
   ``combined_answer`` lists every subtask's result under its agent
   (failed subtasks are listed as FAILED with the reason).
8. **Shows which agent does which task** — every subtask row records
   its agent (``agent_name``), and the API returns the breakdown.
9. **Avoids seven-way distribution for simple requests** — a simple
   request is exactly ONE subtask under ONE agent. (Proven by
   ``tests/test_task_engine.py::test_simple_request_is_one_subtask_one_agent``
   and the live check.)

Execution model — READ THIS HONESTLY
-------------------------------------
Execution is **synchronous inside the ``distribute`` call**: the call
returns only after every subtask has run (or failed). There is **no
background worker / queue yet** — a distributed task only runs while
its API call is executing, and progress is queryable afterwards
because the parent row and every subtask row are persisted in SQLite
before, during and after the run. Queued/background execution is a
later phase's work (see ``documentation/task-engine.md``).

A plan step labelled with a persona instead of an agent (a greeting
plans to ``UNICA`` — the persona answers greetings, not an agent) is
executed by ORION, the general agent: subtasks are agent work, and
the greeting is still answered by the brain under that agent.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from sqlalchemy.orm import Session as SASession

from agents.roster import AGENT_NAMES, get_agent, normalize_agent_name
from agents.service import AgentService, _capability_from_payload
from core_brain import intent as intent_module
from core_brain.planning import plan_for
from database.models import AgentTask, DistributedTask
from personalities import is_valid_persona
from security.audit import write_audit_log
from task_engine.notifications import (
    notify_subtask_failure,
    notify_task_failure,
)
from security.lock import AppLockedError, require_unlocked
from security.permissions import (
    deny_audit,
    has_permission,
    permission_for_capability,
)

MAX_REQUEST_CHARS = 10000
MAX_RESULT_CHARS = 2000
MAX_RETRIES = 1  # one reassignment to a different agent after a failure

AUDIT_DISTRIBUTE = "task_engine.distribute"
AUDIT_SUBTASK_COMPLETE = "task_engine.subtask_complete"
AUDIT_SUBTASK_FAIL = "task_engine.subtask_fail"
AUDIT_SUBTASK_REASSIGN = "task_engine.subtask_reassign"
AUDIT_COMPLETE = "task_engine.complete"


class TaskEngineError(ValueError):
    """A task-engine operation failed (message is safe to show)."""


class EngineValidationError(TaskEngineError):
    """The caller's input is invalid (empty request, bad persona…)."""


class DistributedTaskNotFound(TaskEngineError):
    """The requested distributed task does not exist (for this user)."""


class EngineLockedError(TaskEngineError):
    """A distribution was attempted while the Master Lock is on
    (Phase 13, plan §12). Maps to HTTP 423 at the API layer."""


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _depends_on(row: AgentTask) -> list[int]:
    try:
        parsed = json.loads(row.depends_on or "[]")
    except (ValueError, TypeError):
        return []
    return [int(i) for i in parsed if isinstance(i, int)]


def subtask_to_dict(row: AgentTask) -> dict:
    """Public shape of one subtask (an ``agent_tasks`` row)."""
    return {
        "id": row.id,
        "distributed_task_id": row.distributed_task_id,
        "step_index": row.step_index,
        "agent_name": row.agent_name,
        "title": row.title,
        "status": row.status,
        "depends_on": _depends_on(row),
        "attempts": row.attempts,
        "payload": row.payload,
        "result": row.result,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def progress_for(subtasks: list[AgentTask]) -> dict:
    """Overall progress: done / total (+ failed count, percent done)."""
    total = len(subtasks)
    done = sum(1 for row in subtasks if row.status == "done")
    failed = sum(1 for row in subtasks if row.status == "failed")
    return {
        "total": total,
        "done": done,
        "failed": failed,
        "percent": int(100 * done / total) if total else 0,
    }


def distributed_task_to_dict(
    row: DistributedTask, subtasks: list[AgentTask]
) -> dict:
    """Public shape of a distributed task with its subtask breakdown."""
    ordered = sorted(
        subtasks, key=lambda r: (r.step_index if r.step_index is not None else 0)
    )
    return {
        "id": row.id,
        "request": row.request,
        "intent": row.intent,
        "status": row.status,
        "combined_answer": row.combined_answer,
        "progress": progress_for(ordered),
        "subtasks": [subtask_to_dict(sub) for sub in ordered],
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


class TaskEngine:
    """The central task distribution engine, for one user."""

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
        # ``brain`` is an injected CoreBrain (tests pass one built on
        # the mock provider, or a stub with a .chat() method). When
        # None, one is built lazily on first use from the configured
        # provider chain — the import lives inside the method so this
        # module never imports core_brain.brain at import time.
        self._brain = brain
        self._settings = settings
        # Phase 6 (Master Plan 2 v3, §6): the optional workspace
        # manager is threaded into the engine's own AgentService, so
        # a web subtask ALSO runs a live search through the agent's
        # own real browser workspace (see _run_once). Without one,
        # behaviour is exactly Phase 5: brain only.
        self._workspace_manager = workspace_manager
        self._agents = AgentService(
            db,
            user_id,
            brain=brain,
            settings=settings,
            workspace_manager=workspace_manager,
        )

    # -- workload-aware assignment ----------------------------------------

    def _workload_snapshot(self) -> dict[str, int]:
        """Live open-task count per agent, from the database."""
        return {
            name: self._agents.open_task_count(name) for name in AGENT_NAMES
        }

    @staticmethod
    def _pick_agent(
        specialist: str, counts: dict[str, int], exclude: str | None = None,
        permission: str | None = None, db=None, user_id: int | None = None,
    ) -> str:
        """Pick who runs a step.

        The specialist leads when it is free (0 open tasks) or is still
        the least-loaded agent; otherwise the least-loaded capable agent
        runs it. Every agent is capable of every step (plan §3), so the
        choice is purely workload. Ties are broken in roster order,
        with the specialist preferred on a tie. ``exclude`` removes one
        agent from consideration (used when reassigning after a failure
        — the agent that just failed never gets the same subtask back).
        Phase 13: when ``permission`` is given (with ``db``/``user_id``),
        agents that lack that permission are never picked.
        """
        candidates = [n for n in AGENT_NAMES if n != exclude]
        if permission is not None and db is not None and user_id is not None:
            permitted = [
                n for n in candidates
                if has_permission(db, user_id, n, permission)
            ]
            if permitted:
                candidates = permitted
        # Phase 5 (v3 §5, supplement §4): a paused or stopped agent
        # never gets a step — the Controller's load balancing only
        # spreads work over agents that are actually running. When
        # db/user_id are not given (direct unit use of _pick_agent)
        # there is no stored state to consult, so nothing is filtered.
        if db is not None and user_id is not None:
            from agents.control import runnable_agents

            runnable = set(runnable_agents(db, user_id))
            candidates = [n for n in candidates if n in runnable]
        if not candidates:
            raise TaskEngineError("No agent is available to run this subtask.")
        return min(
            candidates,
            key=lambda name: (
                counts.get(name, 0),
                0 if name == specialist else 1,
                AGENT_NAMES.index(name),
            ),
        )

    # -- reads --------------------------------------------------------------

    def get_distributed_task(self, task_id: int) -> DistributedTask:
        row = (
            self.db.query(DistributedTask)
            .filter(
                DistributedTask.id == task_id,
                DistributedTask.user_id == self.user_id,
            )
            .first()
        )
        if row is None:
            raise DistributedTaskNotFound(
                f"Distributed task {task_id} not found."
            )
        return row

    def subtasks_for(self, distributed_task_id: int) -> list[AgentTask]:
        """A distributed task's subtasks, in plan order."""
        self.get_distributed_task(distributed_task_id)
        return (
            self.db.query(AgentTask)
            .filter(
                AgentTask.user_id == self.user_id,
                AgentTask.distributed_task_id == distributed_task_id,
            )
            .order_by(AgentTask.step_index, AgentTask.id)
            .all()
        )

    def list_distributed_tasks(self, limit: int = 50) -> list[DistributedTask]:
        """Distributed tasks, newest first."""
        return (
            self.db.query(DistributedTask)
            .filter(DistributedTask.user_id == self.user_id)
            .order_by(DistributedTask.created_at.desc(), DistributedTask.id.desc())
            .limit(max(1, min(limit, 200)))
            .all()
        )

    # -- distribution -------------------------------------------------------

    def distribute(
        self,
        request: str,
        persona: str = "unica",
        is_owner: bool = True,
    ) -> DistributedTask:
        """Understand, divide, assign, run, combine — synchronously.

        Returns the finished ``DistributedTask`` row (status ``done``,
        ``partially_failed`` or ``failed``) with its subtask rows
        persisted. Raises :class:`EngineValidationError` for bad input.
        """
        request = (request or "").strip()
        if not request:
            raise EngineValidationError("Request must not be empty.")
        if len(request) > MAX_REQUEST_CHARS:
            raise EngineValidationError(
                "Request must be at most 10000 characters."
            )
        persona = (persona or "unica").strip().lower()
        if not is_valid_persona(persona):
            raise EngineValidationError("persona must be 'unique' or 'unica'.")
        # Phase 13 (plan §12): the Master Lock halts the task engine —
        # no new distributed task starts while it is on.
        try:
            require_unlocked(self.db, self.user_id)
        except AppLockedError as exc:
            raise EngineLockedError(str(exc)) from exc

        brain = self._get_brain()
        provider = getattr(brain, "primary_provider", None)
        intent = intent_module.classify(request, provider)
        plan = plan_for(intent, request)

        parent = DistributedTask(
            user_id=self.user_id,
            request=request,
            intent=intent,
            status="running",
            combined_answer="",
        )
        self.db.add(parent)
        self.db.flush()

        # Decide ALL assignments up front, from one workload snapshot
        # taken before any subtask row exists — otherwise the rows this
        # distribution just created would count as load against the
        # later steps of the same request. Each assignment increments
        # the working counts, so two steps do not pile onto the same
        # least-loaded agent.
        counts = self._workload_snapshot()
        assignments: list[str] = []
        for step in plan.steps:
            specialist = (
                step.agent if step.agent in AGENT_NAMES else "ORION"
            )
            # Phase 13: never assign a step to an agent that lacks the
            # permission its capability needs.
            capability = get_agent(specialist).specialty_capability
            chosen = self._pick_agent(
                specialist,
                counts,
                permission=permission_for_capability(capability),
                db=self.db,
                user_id=self.user_id,
            )
            assignments.append(chosen)
            counts[chosen] = counts.get(chosen, 0) + 1

        subtasks: list[AgentTask] = []
        for i, (step, agent_name) in enumerate(zip(plan.steps, assignments)):
            specialist = step.agent if step.agent in AGENT_NAMES else "ORION"
            capability = get_agent(specialist).specialty_capability
            row = AgentTask(
                user_id=self.user_id,
                agent_name=agent_name,
                title=step.title[:256],
                status="pending",
                payload=(
                    f"capability={capability}"
                    f"; distributed_task_id={parent.id}; step={i}"
                ),
                result="",
                distributed_task_id=parent.id,
                step_index=i,
                depends_on=json.dumps(list(step.depends_on)),
                attempts=0,
            )
            self.db.add(row)
            subtasks.append(row)
        self.db.commit()
        for row in subtasks:
            self.db.refresh(row)
        write_audit_log(
            self.db,
            AUDIT_DISTRIBUTE,
            user_id=self.user_id,
            detail=(
                f"Distributed task {parent.id} created "
                f"(intent={intent}, {len(subtasks)} subtask(s))."
            ),
        )

        # Run in plan order. A step runs only after its dependencies
        # are done; a step whose dependency failed is skipped honestly.
        by_index = {row.step_index: row for row in subtasks}
        for row in subtasks:
            deps = _depends_on(row)
            failed_dep = next(
                (
                    by_index[d]
                    for d in deps
                    if d in by_index and by_index[d].status != "done"
                ),
                None,
            )
            if failed_dep is not None:
                row.status = "failed"
                row.result = (
                    f"Skipped: dependency step {failed_dep.step_index} "
                    f"({failed_dep.title!r}) did not finish "
                    f"(status: {failed_dep.status}). No result was "
                    f"fabricated for this step."
                )[:MAX_RESULT_CHARS]
                self.db.commit()
                write_audit_log(
                    self.db,
                    AUDIT_SUBTASK_FAIL,
                    user_id=self.user_id,
                    detail=(
                        f"Subtask {row.id} of distributed task {parent.id} "
                        f"skipped: dependency step {failed_dep.step_index} "
                        f"{failed_dep.status}."
                    ),
                )
                # Phase 13 (re-audit item 74 / P1-9d): the user is told
                # — a skipped subtask is a finally-failed subtask.
                notify_subtask_failure(
                    self.db, self.user_id, row, reason=row.result
                )
                continue
            self._run_with_retry(row, persona=persona, is_owner=is_owner)

        parent.combined_answer = self._combine_answer(parent, subtasks)
        done = sum(1 for row in subtasks if row.status == "done")
        if done == len(subtasks):
            parent.status = "done"
        elif done > 0:
            parent.status = "partially_failed"
        else:
            parent.status = "failed"
        self.db.commit()
        self.db.refresh(parent)
        write_audit_log(
            self.db,
            AUDIT_COMPLETE,
            user_id=self.user_id,
            detail=(
                f"Distributed task {parent.id} finished "
                f"(status={parent.status}, {done}/{len(subtasks)} "
                f"subtasks done)."
            ),
        )
        if parent.status in ("failed", "partially_failed"):
            # Phase 13 (re-audit item 74 / P1-9d): one task-level
            # notification summarising the failure, alongside the
            # per-subtask notifications created above.
            notify_task_failure(
                self.db,
                self.user_id,
                parent,
                failed_subtasks=[r for r in subtasks if r.status == "failed"],
            )
        return parent

    # -- one subtask: run, retry once on another agent ----------------------

    def _run_with_retry(
        self, row: AgentTask, persona: str, is_owner: bool
    ) -> None:
        """Run one subtask; on failure, retry once with a different agent.

        Status transitions, all persisted: ``pending`` → ``running`` →
        ``done`` | ``failed``; on a first failure the row goes
        ``failed`` → ``reassigned`` (new agent) → ``running`` → ``done``
        | ``failed``.
        """
        first_error = self._permission_failure(row)
        if first_error is None:
            first_error = self._run_once(row, persona=persona, is_owner=is_owner)
        if first_error is None:
            return
        # Agents help one another: hand the subtask to the least-loaded
        # agent other than the one that just failed — never back to it.
        # Phase 13: the helper must hold the permission this subtask
        # needs; a permission refusal is retried with a permitted agent.
        counts = self._workload_snapshot()
        old_agent = row.agent_name
        capability = (
            _capability_from_payload(row.payload)
            or get_agent(old_agent).specialty_capability
        )
        helper = self._pick_agent(
            old_agent,
            counts,
            exclude=old_agent,
            permission=permission_for_capability(capability),
            db=self.db,
            user_id=self.user_id,
        )
        row.agent_name = helper
        row.status = "reassigned"
        row.payload = (row.payload or "") + f"; reassigned_from={old_agent}"
        self.db.commit()
        write_audit_log(
            self.db,
            AUDIT_SUBTASK_REASSIGN,
            user_id=self.user_id,
            detail=(
                f"Subtask {row.id} reassigned from {old_agent} to "
                f"{helper} after failure: {first_error}"
            ),
        )
        second_error = self._permission_failure(row)
        if second_error is None:
            second_error = self._run_once(row, persona=persona, is_owner=is_owner)
        if second_error is None:
            return
        # Both attempts failed: say so plainly, naming both agents and
        # both errors. Never fabricate a result.
        row.status = "failed"
        row.result = (
            f"Task failed on first attempt ({old_agent}): {first_error}; "
            f"and on reassignment ({helper}): {second_error}. "
            f"No result was fabricated."
        )[:MAX_RESULT_CHARS]
        self.db.commit()
        write_audit_log(
            self.db,
            AUDIT_SUBTASK_FAIL,
            user_id=self.user_id,
            detail=(
                f"Subtask {row.id} failed under both {old_agent} and "
                f"{helper}."
            ),
        )
        # Phase 13 (re-audit item 74 / P1-9d): only the FINAL failure
        # notifies the user — a first-attempt failure that was retried
        # never does (the retry may still succeed).
        notify_subtask_failure(self.db, self.user_id, row, reason=row.result)

    def _permission_failure(self, row: AgentTask) -> str | None:
        """Phase 13 (plan §12): the permission check for one subtask
        attempt. Returns None when the agent may run it, or the honest
        refusal text when its permission is revoked (audited). A
        permission refusal is a failure like any other — the engine
        reassigns it to a permitted agent, and never fabricates a
        result for it."""
        capability = (
            _capability_from_payload(row.payload)
            or get_agent(row.agent_name).specialty_capability
        )
        permission = permission_for_capability(capability)
        if has_permission(self.db, self.user_id, row.agent_name, permission):
            return None
        deny_audit(
            self.db, self.user_id, row.agent_name, permission,
            f"subtask {row.id} (capability={capability})",
        )
        return (
            f"Agent {row.agent_name} lacks the {permission!r} permission "
            f"for a {capability} subtask (revoked by the owner)."
        )

    def _run_once(
        self, row: AgentTask, persona: str, is_owner: bool
    ) -> str | None:
        """Run one attempt of a subtask through the Core Brain.

        Returns None on success (row is ``done`` with the brain's
        answer as ``result``), or the error text on failure (row is
        ``failed`` with the honest error as ``result``).
        """
        row.status = "running"
        row.attempts = (row.attempts or 0) + 1
        self.db.commit()
        try:
            brain = self._get_brain()
            result = brain.chat(
                row.title,
                persona=persona,
                is_owner=is_owner,
                agent=row.agent_name,
            )
            row.result = result.answer[:MAX_RESULT_CHARS]
            row.status = "done"
            self.db.commit()
            write_audit_log(
                self.db,
                AUDIT_SUBTASK_COMPLETE,
                user_id=self.user_id,
                detail=(
                    f"Subtask {row.id} done by {row.agent_name} "
                    f"(distributed task {row.distributed_task_id})."
                ),
            )
            # Phase 6 (v3 §6): a web subtask ALSO carries the real
            # live workspace search results — the same append
            # AgentService.create_task does, reused here rather than
            # duplicated. A workspace failure is recorded honestly by
            # that helper and never fakes the done state (the brain
            # did answer).
            if self._workspace_manager is not None:
                capability = (
                    _capability_from_payload(row.payload)
                    or get_agent(row.agent_name).specialty_capability
                )
                if capability in ("web_search", "research"):
                    self._agents._append_live_web_results(row, capability)
            return None
        except Exception as exc:  # BrainError (all providers failed) etc.
            error = str(exc)
            row.result = f"Task failed: {error}"[:MAX_RESULT_CHARS]
            row.status = "failed"
            self.db.commit()
            write_audit_log(
                self.db,
                AUDIT_SUBTASK_FAIL,
                user_id=self.user_id,
                detail=(
                    f"Subtask {row.id} failed under {row.agent_name}: "
                    f"{error}"
                ),
            )
            return error

    # -- combining ----------------------------------------------------------

    @staticmethod
    def _combine_answer(
        parent: DistributedTask, subtasks: list[AgentTask]
    ) -> str:
        """One final answer from every subtask result.

        Each subtask contributes its agent, title and result; a failed
        subtask contributes its honest failure instead of a fabricated
        answer. The combined answer therefore always contains every
        subtask's outcome — nothing is silently dropped.
        """
        lines = [f"Combined answer for: {parent.request}", ""]
        for row in subtasks:
            if row.status == "done":
                lines.append(f"[{row.agent_name}] {row.title}: {row.result}")
            else:
                lines.append(
                    f"[{row.agent_name}] {row.title}: FAILED — {row.result}"
                )
            lines.append("")
        return "\n".join(lines).strip()

    # -- brain --------------------------------------------------------------

    def _get_brain(self):
        """The injected brain, or one built from the provider chain."""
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
