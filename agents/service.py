"""Agent service (Master Plan 1, Phase 6, plan §3/§4).

Dispatch, execution, status/workload, history and cooperation for the
seven agents in :mod:`agents.roster`.

How a task runs
---------------
:meth:`AgentService.create_task` (or :meth:`dispatch`) writes one
``agent_tasks`` row (``pending``), runs it **synchronously through the
Core Brain** — the same brain, the same shared tool registry and the
same provider chain UNIQUE/UNICA use — and then writes the outcome
back onto the row (``done`` with the brain's answer as ``result``, or
``failed`` with the honest error). Nothing is faked: a ``done`` row
means the brain actually answered; a provider failure is a ``failed``
row, never a fabricated answer. Live Gemini work is UNTESTED in this
VM (no API key — never invent or request one); the mock provider is
the test-only default.

Equal capabilities, concretely: ``create_task`` accepts ANY
(capability, agent) pair. The capability only decides what the task
IS (recorded in the row's ``payload``); it never restricts WHO may
run it. ``dispatch`` with no agent picks the specialist for the
capability; ``dispatch`` with an agent runs that agent even when the
capability is not its specialty — that is the proof, and
``tests/test_agents.py`` exercises all 7 × 7 pairs.

Cooperation — handoff / reassign
---------------------------------
:meth:`AgentService.reassign` moves a task to another agent: the SAME
``agent_tasks`` row keeps its title, payload (the full shared context:
capability + detail + everything the first agent produced) and result,
only ``agent_name`` changes, its status becomes ``"reassigned"`` (an
open state — the new agent still owes the work), and the move is
written to the audit log (``agent.task_reassign``). The new agent
therefore sees everything the old one saw and did; no context is lost
in the handoff. Re-running a reassigned task is the Phase 7 task
engine's job — Phase 6 does not silently re-run it.

Status / workload
-----------------
An agent is ``"working"`` when it has at least one open task and
``"idle"`` otherwise. Open means status in ``pending`` / ``running`` /
``reassigned`` (a reassigned task is still owed work, by its new
agent). Counts come from the ``agent_tasks`` table, never from memory.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

from sqlalchemy.orm import Session as SASession

from agents.roster import (
    CAPABILITIES,
    AgentDefinition,
    UnknownAgentError,
    UnknownCapabilityError,
    agent_for_capability,
    get_agent,
    list_agents,
    normalize_agent_name,
    normalize_capability,
)
from agents.control import AgentNotRunnable, require_agent_runnable
from core_brain.verification import (
    format_verification_block,
    verify_research_answer,
)
from database.models import AgentTask
from memory.service import MemoryService
from security.audit import write_audit_log
from security.lock import AppLockedError, require_unlocked
from security.permissions import (
    AUDIT_PERMISSION_DENIED,
    deny_audit,
    has_permission,
    permission_for_capability,
)

# Statuses that count as "this agent still owes work".
OPEN_STATUSES = frozenset({"pending", "running", "reassigned"})
# Statuses a finished task can hold.
DONE_STATUSES = frozenset({"done", "failed"})

AUDIT_TASK_CREATE = "agent.task_create"
AUDIT_TASK_COMPLETE = "agent.task_complete"
AUDIT_TASK_FAIL = "agent.task_fail"
AUDIT_TASK_REASSIGN = "agent.task_reassign"

_MAX_TITLE = 256
_MAX_RESULT = 2000


class AgentError(ValueError):
    """An agent operation failed (message is safe to show)."""


class AgentNotFound(AgentError):
    """The requested agent task does not exist (for this user)."""


class AgentValidationError(AgentError):
    """The caller's input is invalid (empty title, bad capability…)."""


class AgentPermissionDenied(AgentError):
    """The agent lacks the permission for this task (Phase 13, plan §12).
    Maps to HTTP 403 at the API layer, with an audit row."""


class AgentLocked(AgentError):
    """A task was attempted while the Master Lock is on (Phase 13).
    Maps to HTTP 423 at the API layer."""


def _check_agent_allowed(db: SASession, user_id: int, agent_name: str, capability: str) -> None:
    """Phase 13 enforcement, shared by create_task / run_web_search:
    the Master Lock refuses everything, a paused/stopped agent refuses
    new work (Phase 5 lifecycle control — 409 at the API layer), and a
    revoked permission refuses the task (403 + audit). Raises
    AgentLocked / AgentNotRunnable / AgentPermissionDenied."""
    try:
        require_unlocked(db, user_id)
    except AppLockedError as exc:
        raise AgentLocked(str(exc)) from exc
    # Phase 5 (v3 §5, supplement §4): a paused or stopped agent takes
    # no new work — checked before the permission, because the agent
    # is halted outright, not merely unpermitted for this capability.
    require_agent_runnable(db, user_id, agent_name)
    permission = permission_for_capability(capability)
    if not has_permission(db, user_id, agent_name, permission):
        deny_audit(db, user_id, agent_name, permission, f"task (capability={capability})")
        raise AgentPermissionDenied(
            f"Agent {agent_name} does not have the {permission!r} permission "
            f"for a {capability} task. The owner can grant it in the "
            "Security panel."
        )


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _task_dict(row: AgentTask, capability: str | None = None) -> dict:
    return {
        "id": row.id,
        "agent_name": row.agent_name,
        "title": row.title,
        "status": row.status,
        "payload": row.payload,
        "result": row.result,
        "capability": capability,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _capability_from_payload(payload: str) -> str | None:
    """Recover the capability recorded in a task row's payload."""
    for part in (payload or "").split(";"):
        part = part.strip()
        if part.startswith("capability="):
            value = part.split("=", 1)[1].strip()
            return value if value in CAPABILITIES else None
    return None


class AgentService:
    """Dispatch, execution, status and cooperation for one user."""

    def __init__(
        self,
        db: SASession,
        user_id: int,
        brain=None,
        settings=None,
        workspace_manager=None,
        verify_research: bool = True,
    ) -> None:
        self.db = db
        self.user_id = user_id
        # ``brain`` is an injected CoreBrain (tests pass one built on the
        # mock provider). When None, one is built lazily on first use
        # from the configured provider chain — the import lives inside
        # the method so this module never imports core_brain at import
        # time (core_brain.planning imports the roster, so a top-level
        # import here would be a cycle).
        self._brain = brain
        self._settings = settings
        # Phase 13 (Master Plan 2 v3, re-audit items 21+22, §10):
        # research verification is DEFAULT-ON — every live web result
        # appended to a task row is checked against the "at least
        # three independent credible sources" rule and the verification
        # block (verified / unverified / contested + confidence) is
        # appended to the row's result. ``verify_research=False``
        # disables it (kept for callers that verify elsewhere).
        self.verify_research = verify_research
        # ``workspace_manager`` is an injected WorkspaceManager (Phase 8,
        # plan §5). When set, web tasks (``web_search`` / ``research``)
        # run through the agent's OWN real browser workspace and the
        # real result titles/URLs land on the task row — see
        # :meth:`run_web_search` and the augmentation at the end of
        # :meth:`create_task`. When None (the default), tasks run
        # through the Core Brain only, exactly as in Phases 6–7.
        self._workspace_manager = workspace_manager

    # -- roster ------------------------------------------------------------

    def roster(self) -> list[AgentDefinition]:
        return list_agents()

    def get_agent(self, name: str) -> AgentDefinition:
        try:
            return get_agent(name)
        except UnknownAgentError as exc:
            raise AgentValidationError(str(exc)) from exc

    # -- status / workload -------------------------------------------------

    def open_task_count(self, agent_name: str) -> int:
        agent = normalize_agent_name(agent_name)
        return (
            self.db.query(AgentTask)
            .filter(
                AgentTask.user_id == self.user_id,
                AgentTask.agent_name == agent,
                AgentTask.status.in_(list(OPEN_STATUSES)),
            )
            .count()
        )

    def status_for(self, agent_name: str) -> dict:
        """``{"name", "status" ("idle"/"working"), "open_task_count"}``."""
        agent = self.get_agent(agent_name)
        count = self.open_task_count(agent.name)
        return {
            "name": agent.name,
            "status": "working" if count > 0 else "idle",
            "open_task_count": count,
        }

    def agents_with_status(self) -> list[dict]:
        """The whole roster, each entry carrying live status + workload."""
        out: list[dict] = []
        for agent in list_agents():
            info = self.status_for(agent.name)
            out.append(agent.as_dict(status=info["status"], open_task_count=info["open_task_count"]))
        return out

    # -- history -----------------------------------------------------------

    def task_history(
        self,
        agent_name: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[AgentTask]:
        """Past tasks via the shared-memory service (plan §9: agent task
        history lives in ``agent_tasks`` and is read back here)."""
        if agent_name is not None:
            agent_name = normalize_agent_name(agent_name)
        if status is not None:
            status = status.strip().lower()
            if status not in ("pending", "running", "done", "failed", "reassigned"):
                raise AgentValidationError(
                    "status must be pending, running, done, failed or reassigned."
                )
        return MemoryService(self.db, self.user_id).agent_task_history(
            agent_name=agent_name, status=status, limit=limit
        )

    def get_task(self, task_id: int) -> AgentTask:
        row = (
            self.db.query(AgentTask)
            .filter(AgentTask.id == task_id, AgentTask.user_id == self.user_id)
            .first()
        )
        if row is None:
            raise AgentNotFound(f"Agent task {task_id} not found.")
        return row

    # -- dispatch + execution ----------------------------------------------

    def dispatch(
        self,
        title: str,
        detail: str = "",
        capability: str | None = None,
        agent_name: str | None = None,
        persona: str = "unica",
        is_owner: bool = True,
    ) -> AgentTask:
        """Run a task under an agent.

        - ``agent_name`` given → that agent runs it, whatever the
          capability is (equal capabilities).
        - ``agent_name`` omitted → the specialist for ``capability``
          runs it (default routing); ``capability`` omitted too → the
          title is classified and the matching specialist runs it.
        Returns the finished ``AgentTask`` row (``done`` or ``failed``).
        """
        if agent_name is not None:
            agent = self.get_agent(agent_name).name
        elif capability is not None:
            agent = agent_for_capability(normalize_capability(capability))
        else:
            agent = self._agent_for_title(title)
        capability = (
            normalize_capability(capability)
            if capability is not None
            else get_agent(agent).specialty_capability
        )
        return self.create_task(
            agent_name=agent,
            title=title,
            detail=detail,
            capability=capability,
            persona=persona,
            is_owner=is_owner,
        )

    def dispatch_by_capability(
        self,
        capability: str,
        title: str,
        detail: str = "",
        persona: str = "unica",
        is_owner: bool = True,
    ) -> AgentTask:
        """Run a task under its specialist (default routing only)."""
        return self.dispatch(
            title=title,
            detail=detail,
            capability=normalize_capability(capability),
            persona=persona,
            is_owner=is_owner,
        )

    def create_task(
        self,
        agent_name: str,
        title: str,
        detail: str = "",
        capability: str | None = None,
        persona: str = "unica",
        is_owner: bool = True,
    ) -> AgentTask:
        """Create an ``agent_tasks`` row and run it through the brain.

        Status transitions, all persisted: ``pending`` → ``running`` →
        ``done`` (brain answered) or ``failed`` (brain raised — the
        error text is the result, never a fabricated answer).
        """
        agent = self.get_agent(agent_name).name
        title = (title or "").strip()
        if not title:
            raise AgentValidationError("Task title must not be empty.")
        if len(title) > _MAX_TITLE:
            raise AgentValidationError("Task title must be at most 256 characters.")
        if capability is None:
            capability = get_agent(agent).specialty_capability
        else:
            try:
                capability = normalize_capability(capability)
            except UnknownCapabilityError as exc:
                raise AgentValidationError(str(exc)) from exc
        # Phase 13 (plan §12): the Master Lock refuses new tasks, and a
        # revoked permission refuses the task (403 + audit) — before any
        # row is written or any brain call is made.
        _check_agent_allowed(self.db, self.user_id, agent, capability)
        detail = (detail or "").strip()
        payload = f"capability={capability}"
        if detail:
            payload += f"; detail={detail}"
        row = AgentTask(
            user_id=self.user_id,
            agent_name=agent,
            title=title,
            status="pending",
            payload=payload,
            result="",
        )
        self.db.add(row)
        self.db.commit()
        self.db.refresh(row)
        write_audit_log(
            self.db,
            AUDIT_TASK_CREATE,
            user_id=self.user_id,
            detail=f"Task {row.id} created for {agent} (capability={capability}).",
        )
        self._run(row, capability=capability, persona=persona, is_owner=is_owner)
        # Phase 8 (plan §5): a web task under an agent that owns a real
        # browser workspace ALSO runs a live search through that
        # workspace, and the real result titles/URLs are appended to
        # the row. The brain's answer stays first; a failed live search
        # is recorded honestly and never fakes the row's ``done`` state
        # (the brain did answer). Only applies when a workspace manager
        # was injected — without one, behaviour is exactly Phase 6–7.
        if (
            self._workspace_manager is not None
            and capability in ("web_search", "research")
            and row.status == "done"
        ):
            self._append_live_web_results(row, capability)
        return row

    def _with_verification(
        self, base: str, sources: list[dict], question: str
    ) -> str:
        """Append the research-verification block to a result text.

        Room for the block is reserved first, so the block itself is
        never truncated away by the ``_MAX_RESULT`` cap. With
        verification disabled, or with no sources, the text is
        returned (capped) unchanged.
        """
        if not self.verify_research or not sources:
            return base[:_MAX_RESULT]
        verified = verify_research_answer(base, sources, question=question)
        block = format_verification_block(verified.verification)
        head = base[: max(0, _MAX_RESULT - len(block) - 2)]
        return head.rstrip() + "\n\n" + block

    def _append_live_web_results(self, row: AgentTask, capability: str) -> None:
        """Append real workspace search results to a finished web task row."""
        assert self._workspace_manager is not None
        detail = self._detail_from_payload(row.payload)
        query = row.title + (f" {detail}" if detail else "")
        try:
            outcome = self._workspace_manager.search(row.agent_name, query)
        except Exception as exc:  # workspace unavailable — say so, don't fake
            row.result = (
                row.result + f"\n\nLive web search unavailable: {exc}"
            )[:_MAX_RESULT]
            self.db.commit()
            return
        results = outcome.get("results") or []
        if results:
            lines = "\n".join(
                f"{i}. {entry['title']} — {entry['url']}"
                for i, entry in enumerate(results, start=1)
            )
            base = (
                row.result
                + f"\n\nLive web results (via {row.agent_name} workspace, "
                + f"engine: {outcome.get('engine', '')}):\n{lines}"
            )
            # Phase 13 (§10): verify the live sources and mark the
            # answer verified / unverified / contested (default-on).
            row.result = self._with_verification(base, results, query)
        else:
            row.result = (
                row.result
                + "\n\nLive web search: "
                + f"{outcome.get('status', 'no_results')} — no results "
                + "returned, none fabricated."
            )[:_MAX_RESULT]
        self.db.commit()

    # -- live web tasks (Phase 8, plan §5) --------------------------------

    def run_web_search(
        self,
        agent_name: str,
        query: str,
        persona: str = "unica",
        engine: str | None = None,
    ) -> AgentTask:
        """Run a web-search task ENTIRELY through the agent's own real
        browser workspace (NOVA leads web search, ORION leads research —
        but any agent may run one, equal capabilities, plan §3).

        The task row records the real result titles/URLs as its result
        and ``done``; a blocked engine (``challenge_detected``) or a
        workspace failure is a ``failed`` row naming the honest reason —
        never a fabricated answer. Requires a workspace manager; without
        one this raises :class:`AgentValidationError` instead of
        pretending a search happened.
        """
        agent = self.get_agent(agent_name).name
        query = (query or "").strip()
        if not query:
            raise AgentValidationError("Search query must not be empty.")
        if self._workspace_manager is None:
            raise AgentValidationError(
                "No browser workspace is configured for live web search."
            )
        # Phase 13 (plan §12): a web search needs the agent's "browse"
        # permission, and the Master Lock refuses it outright.
        _check_agent_allowed(self.db, self.user_id, agent, "web_search")
        row = AgentTask(
            user_id=self.user_id,
            agent_name=agent,
            title=f"Web search: {query}",
            status="pending",
            payload=f"capability=web_search; detail={query}",
            result="",
        )
        self.db.add(row)
        self.db.commit()
        self.db.refresh(row)
        write_audit_log(
            self.db,
            AUDIT_TASK_CREATE,
            user_id=self.user_id,
            detail=f"Web-search task {row.id} created for {agent}.",
        )
        row.status = "running"
        self.db.commit()
        try:
            outcome = self._workspace_manager.search(agent, query, engine=engine)
        except Exception as exc:
            row.result = f"Task failed: {exc}"[:_MAX_RESULT]
            row.status = "failed"
            self.db.commit()
            write_audit_log(
                self.db,
                AUDIT_TASK_FAIL,
                user_id=self.user_id,
                detail=f"Web-search task {row.id} failed under {agent}: {exc}",
            )
            return row
        results = outcome.get("results") or []
        if outcome.get("status") == "ready" and results:
            lines = "\n".join(
                f"{i}. {entry['title']} — {entry['url']}"
                for i, entry in enumerate(results, start=1)
            )
            base = (
                f"Live web search for {query!r} "
                f"(engine: {outcome.get('engine', '')}):\n{lines}"
            )
            # Phase 13 (§10): verify the live sources and mark the
            # answer verified / unverified / contested (default-on).
            row.result = self._with_verification(base, results, query)
            row.status = "done"
            self.db.commit()
            write_audit_log(
                self.db,
                AUDIT_TASK_COMPLETE,
                user_id=self.user_id,
                detail=f"Web-search task {row.id} done by {agent} "
                f"({len(results)} results, engine={outcome.get('engine', '')}).",
            )
        else:
            row.result = (
                f"Live web search for {query!r} returned no results: "
                f"{outcome.get('status', 'no_results')} "
                f"({outcome.get('current_url', '')}). No results fabricated."
            )[:_MAX_RESULT]
            row.status = "failed"
            self.db.commit()
            write_audit_log(
                self.db,
                AUDIT_TASK_FAIL,
                user_id=self.user_id,
                detail=f"Web-search task {row.id} under {agent}: "
                f"{outcome.get('status', 'no_results')}.",
            )
        return row

    def _run(
        self,
        row: AgentTask,
        capability: str,
        persona: str = "unica",
        is_owner: bool = True,
    ) -> None:
        """Execute one pending row through the Core Brain."""
        row.status = "running"
        self.db.commit()
        prompt = row.title
        detail = self._detail_from_payload(row.payload)
        if detail:
            prompt += f"\n{detail}"
        try:
            brain = self._get_brain()
            result = brain.chat(
                prompt,
                persona=persona,
                is_owner=is_owner,
                agent=row.agent_name,
            )
            row.result = result.answer[:_MAX_RESULT]
            row.status = "done"
            self.db.commit()
            write_audit_log(
                self.db,
                AUDIT_TASK_COMPLETE,
                user_id=self.user_id,
                detail=f"Task {row.id} done by {row.agent_name} "
                f"(capability={capability}, provider={result.provider}).",
            )
        except Exception as exc:  # BrainError (all providers failed) etc.
            row.result = f"Task failed: {exc}"[:_MAX_RESULT]
            row.status = "failed"
            self.db.commit()
            write_audit_log(
                self.db,
                AUDIT_TASK_FAIL,
                user_id=self.user_id,
                detail=f"Task {row.id} failed under {row.agent_name}: {exc}",
            )

    @staticmethod
    def _detail_from_payload(payload: str) -> str:
        for part in (payload or "").split(";"):
            part = part.strip()
            if part.startswith("detail="):
                return part.split("=", 1)[1].strip()
        return ""

    def _agent_for_title(self, title: str) -> str:
        """Classify a bare title (no agent, no capability) to a specialist."""
        from core_brain.intent import classify_rules

        return agent_for_capability(_intent_capability(classify_rules(title or "")))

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

    # -- cooperation: reassign / handoff -----------------------------------

    def reassign(self, task_id: int, to_agent: str) -> AgentTask:
        """Hand a task to another agent (cooperation, plan §3/§4).

        The SAME row moves: title, payload (capability + detail + the
        shared context) and result travel with it; only ``agent_name``
        changes and status becomes ``"reassigned"`` — still open work,
        now owed by the new agent. The move is audited
        (``agent.task_reassign``) with the from → to names. The task is
        NOT re-run here: re-execution of reassigned work is the Phase 7
        task engine's job.
        """
        new_agent = self.get_agent(to_agent).name
        row = self.get_task(task_id)
        if row.agent_name == new_agent:
            raise AgentValidationError(
                f"Task {task_id} is already assigned to {new_agent}."
            )
        old_agent = row.agent_name
        row.agent_name = new_agent
        row.status = "reassigned"
        row.payload = (row.payload or "") + f"; reassigned_from={old_agent}"
        self.db.commit()
        self.db.refresh(row)
        write_audit_log(
            self.db,
            AUDIT_TASK_REASSIGN,
            user_id=self.user_id,
            detail=f"Task {task_id} reassigned from {old_agent} to {new_agent}.",
        )
        return row


def _intent_capability(intent: str) -> str:
    """Map a brain intent onto the capability it exercises."""
    return {
        "research": "research",
        "question": "research",
        "web_search": "web_search",
        "social_media": "social_media",
        "read_document": "files_documents",
        "write_code": "coding",
        "run_code": "coding",
        "data_analysis": "data_analysis",
        "scheduling": "scheduling",
        "general": "research",
        "greeting": "research",
    }.get(intent, "research")


def task_to_dict(row: AgentTask) -> dict:
    """Public shape of an agent task, with its capability recovered."""
    return _task_dict(row, capability=_capability_from_payload(row.payload))
