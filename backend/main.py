"""UNIQUE AI FastAPI backend (Master Plan 1, Phase 2, plan §13/§14).

Endpoints (Phase 2 scope):
- GET  /health — liveness check (also verifies the database is reachable)
- POST /api/auth/register — owner/user registration
- POST /api/auth/login — login, returns a bearer session token
- POST /api/auth/logout — revoke the current session
- GET  /api/auth/me — the authenticated user's profile

Phase 3 (Core Brain) and Phase 4 (personas) add:
- GET  /api/brain/providers — configured LLM providers (no keys leaked)
- POST /api/brain/chat — one chat turn with the active/explicit persona
- GET  /api/personas — both personas + voice config + which is active
- GET  /api/personas/current — the active persona
- POST /api/personas/switch — owner-only persona switch (lossless)

Phase 5 (shared memory, plan §9) adds:
- GET/POST /api/memory, PATCH/DELETE /api/memory/{id} — long-term memory
- GET  /api/memory/search — ranked search over memories + messages
- GET  /api/memory/conversations (+/{id}) — conversation history
- GET/PUT /api/memory/preferences — user preferences
- GET/POST /api/memory/projects/{id}/notes — project memory
- GET  /api/memory/agent-tasks — agent task history
- GET  /api/memory/export — full JSON export
- GET  /api/memory/backup — Fernet-encrypted backup (plaintext if no key)
- POST /api/memory/import — restore from an export/backup (merge/replace)
Phase 6 (seven agents, plan §3) adds:
- GET  /api/agents — the seven-agent roster (specialty, capabilities,
  live status, open-task counts)
- GET  /api/agents/{name} — one agent + its recent tasks
- GET  /api/agents/{name}/tasks — that agent's task history
- POST /api/agents/{name}/task — owner-only: create + run a task for
  that agent through the Core Brain (any capability, any agent)
- POST /api/agents/tasks/{id}/reassign — owner-only: hand a task to
  another agent (audited, shared context travels on the task row)
Unknown agent → 404; bad input → 400. Task creation and reassignment
are owner-only; roster/history reads need any authenticated user.

Phase 7 (task distribution engine, plan §4) adds:
- POST /api/tasks/distribute — owner-only: understand a request,
  divide it into subtasks, assign by workload, run them (retrying a
  failed subtask once with another agent), combine the results
- GET  /api/tasks/{id} — one distributed task + subtasks + progress
- GET  /api/tasks — distributed tasks, newest first, with progress
Unknown distributed task → 404; bad input → 400. Distribution is
owner-only; reads need any authenticated user (scoped to their own
tasks).

Phase 8 (seven live browser workspaces, plan §5) adds:
- GET  /api/workspaces — all seven workspaces with live status
- GET  /api/workspaces/{agent} — one agent's workspace status
- POST /api/workspaces/{agent}/navigate {url} — real page load
- POST /api/workspaces/{agent}/search {query, engine?} — real search
  through the agent's own workspace; real result titles/URLs are
  stored on a new agent task row (NOVA/ORION web tasks run here)
- GET  /api/workspaces/{agent}/screenshot — real PNG of the page
- POST /api/workspaces/{agent}/close — close the agent's context
All workspace endpoints are owner-only. Unknown agent → 404, bad
input → 400, no token → 401, non-owner → 403, browser failure → 502.
A login/CAPTCHA page is reported as login_required /
challenge_detected — never bypassed.
Phase 11 (voice conversation system, plan §10) adds:
- GET  /api/voice/status — TTS/STT/VAD providers + per-persona voices
  and live settings (owner-only)
- POST /api/voice/settings — speed / volume / pitch per persona,
  persisted as preference rows (owner-only)
- POST /api/voice/synthesize — text → streamed audio (owner-only;
  provider + media type in response headers)
- WS   /ws/voice — mic audio in (16 kHz PCM16), transcript + reply
  audio out, barge-in interruption, reconnectable (owner token in
  the ``?token=`` query parameter — browsers cannot set headers on
  a WebSocket handshake)

Phase 12 (social media + other integrations, plan §11) adds:
- GET  /api/integrations — all eight integrations, honest statuses
- GET  /api/integrations/{name} — detail: required credentials,
  supported workflows, last live-test result
- POST /api/integrations/{name}/test — one live connection test
  (409 needs-credentials, 502 provider failure, 200 only on a real
  success — never a fake "connected")
- POST /api/integrations/{name}/read — a read-only workflow
  (search / list / profile), executed immediately, credential-gated
- POST /api/integrations/{name}/draft — step 1 of the two-step
  send/publish/delete flow: validates + stores a draft, executes
  nothing
- POST /api/integrations/{name}/confirm — step 2: executes the draft
  only on this explicit call carrying the draft id
All integration endpoints are owner-only. No direct send/publish
endpoint exists anywhere — a mutating action without a confirmed
draft is refused by design.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import time

from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect, status
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session as SASession

# Allow running from the repo root without installing the package.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.settings import Settings, get_settings
from core_brain.brain import BrainError, CoreBrain
from core_brain.providers import describe_providers, provider_chain
from agents.roster import get_agent as get_agent_definition
from agents.roster import is_valid_agent
from agents.service import (
    AgentNotFound,
    AgentService,
    AgentValidationError,
    task_to_dict,
)
from database.models import (
    AgentTask,
    AuditLog,
    Conversation,
    ConversationMessage,
    DistributedTask,
    Memory,
    Project,
    Session as UserSession,
    User,
)
from database.session import get_db, init_db
from task_engine.engine import (
    DistributedTaskNotFound,
    EngineValidationError,
    TaskEngine,
    distributed_task_to_dict,
)
from memory.service import (
    MemoryDecryptionError,
    MemoryNotFound,
    MemoryService,
    MemoryValidationError,
    export_memory,
    import_memory,
    make_backup,
)
from personalities import get_persona, is_valid_persona, list_personas
from personalities.service import get_active_persona, set_active_persona
from security.audit import write_audit_log
from security.auth import AuthError, get_user_from_token, login, logout, register_user
from browser.manager import (
    WorkspaceError,
    WorkspaceManager,
    WorkspaceValidationError,
)
from voice.errors import TTSError, VoiceProviderUnavailable
from voice.service import VoiceService
from integrations.base import (
    IntegrationError,
    NeedsCredentialsError,
    UnsupportedActionError,
)
from integrations.service import (
    DraftNotFound,
    DraftNotPending,
    IntegrationNotFound,
    IntegrationService,
)


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1)
    display_name: str = Field(default="", max_length=128)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1)


class UserResponse(BaseModel):
    id: int
    username: str
    display_name: str
    is_owner: bool

    model_config = {"from_attributes": True}


class LoginResponse(BaseModel):
    token: str
    token_type: str = "bearer"
    user: UserResponse


class BrainChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=10000)
    conversation_id: int | None = None
    # Optional: when omitted, the user's ACTIVE persona answers (default
    # UNICA until switched). An explicit value selects that persona.
    persona: str | None = Field(default=None, max_length=16)


class PersonaVoiceResponse(BaseModel):
    gender: str
    provider: str
    voice_id: str
    language: str
    fallback_provider: str
    fallback_voice_id: str
    rate: float
    pitch: float
    volume: float
    status: str
    implemented_in_phase: int


class PersonaResponse(BaseModel):
    name: str
    display_name: str
    gender: str
    description: str
    languages: list[str]
    is_default: bool
    is_active: bool
    shared_memory: bool
    coordinated_agents: list[str]
    voice: PersonaVoiceResponse


class SwitchPersonaRequest(BaseModel):
    persona: str = Field(..., min_length=1, max_length=16)


class SwitchPersonaResponse(BaseModel):
    active_persona: str
    display_name: str
    previous_persona: str


class VoiceSynthesizeRequest(BaseModel):
    # Validated manually (not with min_length) so bad input is a 400,
    # not a 422 — the voice API promises 400 for bad input.
    text: str = Field(default="")
    persona: str | None = Field(default=None, max_length=16)
    rate: float | None = None
    volume: float | None = None
    pitch: float | None = None


class VoiceSettingsRequest(BaseModel):
    persona: str = Field(default="", max_length=16)
    rate: float | None = None
    volume: float | None = None
    pitch: float | None = None


class VoiceSettingsResponse(BaseModel):
    persona: str
    display_name: str
    voice_id: str
    provider: str
    fallback_provider: str
    fallback_voice_id: str
    rate: float
    volume: float
    pitch: float


class BrainSubtaskResponse(BaseModel):
    id: int
    agent_name: str
    title: str
    status: str


class MemoryResponse(BaseModel):
    id: int
    persona: str
    kind: str
    title: str
    content: str
    project_id: int | None = None
    created_at: str | None = None
    updated_at: str | None = None


class BrainChatResponse(BaseModel):
    conversation_id: int
    answer: str
    intent: str
    provider: str
    persona: str
    plan: dict
    subtasks: list[BrainSubtaskResponse]
    tools_used: list[str]
    # Phase 5: which long-term memories were recalled for this turn, and
    # how many recent conversation turns were passed in as context.
    recalled_memories: list[MemoryResponse] = []
    recent_turns: int = 0


class MemoryCreateRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=20000)
    kind: str = Field(default="note", max_length=16)
    persona: str = Field(default="shared", max_length=16)
    title: str = Field(default="", max_length=256)


class MemoryUpdateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=256)
    content: str | None = Field(default=None, min_length=1, max_length=20000)
    kind: str | None = Field(default=None, max_length=16)
    persona: str | None = Field(default=None, max_length=16)


class MemorySearchHit(BaseModel):
    id: int
    persona: str | None = None
    kind: str | None = None
    title: str | None = None
    content: str
    project_id: int | None = None
    score: int
    created_at: str | None = None


class MessageSearchHit(BaseModel):
    id: int
    conversation_id: int
    conversation_persona: str | None = None
    role: str
    content: str
    score: int
    created_at: str | None = None


class MemorySearchResponse(BaseModel):
    query: str
    memories: list[MemorySearchHit]
    messages: list[MessageSearchHit]


class ConversationSummaryResponse(BaseModel):
    id: int
    persona: str
    title: str
    message_count: int
    last_message: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class ConversationMessageResponse(BaseModel):
    id: int
    role: str
    content: str
    created_at: str | None = None


class ConversationDetailResponse(BaseModel):
    id: int
    persona: str
    title: str
    created_at: str | None = None
    updated_at: str | None = None
    messages: list[ConversationMessageResponse]


class PreferenceResponse(BaseModel):
    key: str
    value: str


class PreferenceSetRequest(BaseModel):
    value: str = Field(default="", max_length=20000)


class ProjectNoteCreateRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=20000)
    title: str = Field(default="", max_length=256)
    persona: str = Field(default="shared", max_length=16)


class AgentTaskResponse(BaseModel):
    id: int
    agent_name: str
    title: str
    status: str
    payload: str
    result: str
    created_at: str | None = None
    updated_at: str | None = None


class ImportRequest(BaseModel):
    mode: str = Field(default="merge", max_length=16)
    # Either "data" (an export document) or "backup" (a backup envelope).
    data: dict | None = None
    backup: dict | None = None


class ImportResponse(BaseModel):
    mode: str
    counts: dict
    skipped_reasons: list[str]


class ProviderResponse(BaseModel):
    name: str
    model: str
    active: bool
    configured: bool
    vision: bool
    streaming: bool


class AgentResponse(BaseModel):
    name: str
    specialty: str
    specialty_capability: str
    description: str
    capabilities: list[str]
    status: str
    open_task_count: int
    recent_tasks: list[AgentTaskResponse] = []


class AgentTaskCreateRequest(BaseModel):
    # Validated manually (not with min_length) so bad input is a 400,
    # not a 422 — the agents API promises 400 for bad input.
    title: str = Field(default="")
    detail: str = Field(default="", max_length=10000)
    capability: str | None = Field(default=None, max_length=32)
    persona: str | None = Field(default=None, max_length=16)


class AgentTaskRunResponse(AgentTaskResponse):
    capability: str | None = None


class ReassignRequest(BaseModel):
    to_agent: str = Field(default="", max_length=16)


class DistributeRequest(BaseModel):
    # Validated manually (not with min_length) so bad input is a 400,
    # not a 422 — the tasks API promises 400 for bad input.
    request: str = Field(default="")
    persona: str | None = Field(default=None, max_length=16)


class SubtaskResponse(BaseModel):
    id: int
    distributed_task_id: int | None = None
    step_index: int | None = None
    agent_name: str
    title: str
    status: str
    depends_on: list[int] = []
    attempts: int = 0
    payload: str = ""
    result: str = ""
    created_at: str | None = None
    updated_at: str | None = None


class WorkspaceNavigateRequest(BaseModel):
    # Validated manually (not with min_length) so bad input is a 400,
    # not a 422 — the workspaces API promises 400 for bad input.
    url: str = Field(default="")


class WorkspaceSearchRequest(BaseModel):
    # Validated manually (not with min_length) so bad input is a 400,
    # not a 422. ``engine`` is optional: duckduckgo / bing / wikipedia;
    # when omitted the chain duckduckgo → bing → wikipedia is tried.
    query: str = Field(default="")
    engine: str | None = Field(default=None, max_length=16)


class WorkspaceSearchResult(BaseModel):
    title: str
    url: str


class WorkspaceTabResponse(BaseModel):
    url: str
    title: str


class WorkspaceSearchRecord(BaseModel):
    query: str
    engine: str
    status: str
    result_count: int
    at: str | None = None


class WorkspaceResponse(BaseModel):
    agent: str
    status: str
    current_url: str
    current_title: str
    current_task: str
    tabs: list[WorkspaceTabResponse]
    searches: list[WorkspaceSearchRecord]
    results: list[WorkspaceSearchResult]
    results_engine: str
    result_count: int
    logs: list[str]
    last_error: str
    recovery_status: str
    screenshot_count: int
    profile_dir: str


class WorkspaceSearchResponse(BaseModel):
    agent: str
    query: str
    engine: str
    status: str
    task_status: str
    task_id: int | None = None
    results: list[WorkspaceSearchResult]
    result_count: int
    current_url: str
    current_title: str


class TaskProgressResponse(BaseModel):
    total: int
    done: int
    failed: int
    percent: int


class DistributedTaskResponse(BaseModel):
    id: int
    request: str
    intent: str
    status: str
    combined_answer: str
    progress: TaskProgressResponse
    subtasks: list[SubtaskResponse]
    created_at: str | None = None
    updated_at: str | None = None


class SystemResourceResponse(BaseModel):
    load_1m: float | None = None
    load_5m: float | None = None
    load_15m: float | None = None
    cpu_count: int | None = None
    memory_total_mb: int | None = None
    memory_available_mb: int | None = None
    memory_used_percent: float | None = None
    disk_total_gb: float | None = None
    disk_free_gb: float | None = None
    disk_used_percent: float | None = None
    uptime_seconds: int


class SystemFeatureResponse(BaseModel):
    available: bool
    phase: int
    note: str


class SystemStatusResponse(BaseModel):
    status: str
    database: str
    resources: SystemResourceResponse
    counts: dict[str, int]
    providers: list[ProviderResponse]
    secrets_encrypted: bool
    workspaces: list[dict]
    features: dict[str, SystemFeatureResponse]


class ActivityEntryResponse(BaseModel):
    id: int
    event: str
    detail: str
    created_at: str | None = None


class IntegrationDraftRequest(BaseModel):
    # Validated manually so bad input is a 400, not a 422.
    action: str = Field(default="")
    payload: dict = Field(default_factory=dict)


class IntegrationConfirmRequest(BaseModel):
    draft_id: str = Field(default="")


class IntegrationReadRequest(BaseModel):
    action: str = Field(default="")
    params: dict = Field(default_factory=dict)


# Phase 9 (plan §6): process start time for the dashboard's uptime readout.
_PROCESS_STARTED_AT = time.time()


def _system_resources() -> SystemResourceResponse:
    """Host resource readings from the standard library only (no psutil
    in this environment): load average, /proc/meminfo, disk usage."""
    load_1m = load_5m = load_15m = None
    try:
        load_1m, load_5m, load_15m = os.getloadavg()
    except (AttributeError, OSError):
        pass
    mem_total = mem_available = None
    try:
        with open("/proc/meminfo", encoding="utf-8") as handle:
            for line in handle:
                key, _, value = line.partition(":")
                if key == "MemTotal":
                    mem_total = int(value.split()[0]) // 1024
                elif key == "MemAvailable":
                    mem_available = int(value.split()[0]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    mem_used_pct = None
    if mem_total and mem_available is not None and mem_total > 0:
        mem_used_pct = round((mem_total - mem_available) / mem_total * 100, 1)
    disk_total = disk_free = disk_used_pct = None
    try:
        usage = shutil.disk_usage(os.path.dirname(os.path.abspath(__file__)))
        disk_total = round(usage.total / (1024**3), 1)
        disk_free = round(usage.free / (1024**3), 1)
        disk_used_pct = round((usage.total - usage.free) / usage.total * 100, 1)
    except OSError:
        pass
    return SystemResourceResponse(
        load_1m=load_1m,
        load_5m=load_5m,
        load_15m=load_15m,
        cpu_count=os.cpu_count(),
        memory_total_mb=mem_total,
        memory_available_mb=mem_available,
        memory_used_percent=mem_used_pct,
        disk_total_gb=disk_total,
        disk_free_gb=disk_free,
        disk_used_percent=disk_used_pct,
        uptime_seconds=int(time.time() - _PROCESS_STARTED_AT),
    )


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


def _current_user(
    request: Request,
    authorization: str | None = Header(default=None),
    db: SASession = Depends(get_db),
) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token.")
    token = authorization[7:].strip()
    user = get_user_from_token(db, token)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session.")
    return user


def _current_owner(user: User = Depends(_current_user)) -> User:
    """Owner-only endpoints (memory, agents, persona admin): the owner's
    data and controls; a non-owner account gets 403, not a silent peek."""
    if not user.is_owner:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the owner may perform this action.",
        )
    return user


def _iso(value) -> str | None:
    if value is None:
        return None
    from datetime import timezone as _tz

    if value.tzinfo is None:
        value = value.replace(tzinfo=_tz.utc)
    return value.isoformat()


def _memory_response(row: Memory) -> MemoryResponse:
    return MemoryResponse(
        id=row.id,
        persona=row.persona,
        kind=row.kind,
        title=row.title,
        content=row.content,
        project_id=row.project_id,
        created_at=_iso(row.created_at),
        updated_at=_iso(row.updated_at),
    )


def _agent_task_response(row: AgentTask) -> AgentTaskResponse:
    return AgentTaskResponse(
        id=row.id,
        agent_name=row.agent_name,
        title=row.title,
        status=row.status,
        payload=row.payload,
        result=row.result,
        created_at=_iso(row.created_at),
        updated_at=_iso(row.updated_at),
    )


def _agents_service(
    user: User,
    db: SASession,
    settings: Settings,
    workspace_manager: WorkspaceManager | None = None,
) -> AgentService:
    return AgentService(
        db, user.id, settings=settings, workspace_manager=workspace_manager
    )


def _agent_or_404(name: str):
    """The agent definition for ``name``, or a 404 for an unknown agent."""
    if not is_valid_agent(name):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown agent {name!r}.",
        )
    return get_agent_definition(name)


def _memory_service(user: User, db: SASession) -> MemoryService:
    return MemoryService(db, user.id)


def _memory_error_to_http(exc: Exception) -> HTTPException:
    if isinstance(exc, MemoryNotFound):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, MemoryDecryptionError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        )
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


def _run_brain_chat_turn(
    db: SASession,
    user: User,
    settings: Settings,
    message: str,
    persona: str,
    conversation_id: int | None = None,
) -> BrainChatResponse:
    """One Core Brain turn: recall memory, ask the provider, persist
    both messages + one agent-task row per plan step (Phases 3+5).

    Shared by ``POST /api/brain/chat`` and the Phase 11 voice
    WebSocket, so a spoken turn is remembered exactly like a typed
    one. Raises HTTPException (404 unknown conversation, 502 brain
    failure) — the caller maps it to its own transport.
    """
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    # Resolve the conversation FIRST so a bad conversation_id fails
    # before the brain does any work.
    if conversation_id is not None:
        conversation = (
            db.query(Conversation)
            .filter(
                Conversation.id == conversation_id,
                Conversation.user_id == user.id,
            )
            .first()
        )
        if conversation is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found.",
            )
    else:
        conversation = Conversation(
            user_id=user.id,
            persona=persona,
            title=message.strip()[:60] or "Conversation",
        )
        db.add(conversation)
        db.flush()
    try:
        brain = CoreBrain(
            providers=provider_chain(settings),
            settings=settings,
            documents_base_dir=repo_root,
        )
        # Phase 5 (plan §9): recall relevant long-term memory + the
        # recent turns of this conversation, and pass both into the
        # provider call. The mock provider echoes recalled context in
        # its answer, proving the recall reached the model.
        memory_service = MemoryService(db, user.id)
        recalled_rows = memory_service.recall_long_term(
            message, persona=persona, limit=5
        )
        recent_messages = memory_service.recent_context(conversation.id, turns=6)
        memory_context = "\n".join(
            f"- [{row.kind}] {(row.title + ': ') if row.title else ''}{row.content}"
            for row in recalled_rows
        )
        result = brain.chat(
            message,
            persona=persona,
            is_owner=user.is_owner,
            memory_context=memory_context,
            recalled_memories=[
                {
                    "id": row.id,
                    "persona": row.persona,
                    "kind": row.kind,
                    "title": row.title,
                    "content": row.content,
                    "project_id": row.project_id,
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
                for row in recalled_rows
            ],
            recent_context=[
                {"role": m.role, "content": m.content} for m in recent_messages
            ],
        )
    except BrainError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc

    # Persist both messages + one agent-task row per plan step
    # (Phase 2 models, plan §9).
    db.add(
        ConversationMessage(
            conversation_id=conversation.id, role="user", content=message
        )
    )
    db.add(
        ConversationMessage(
            conversation_id=conversation.id, role="assistant", content=result.answer
        )
    )
    subtasks: list[BrainSubtaskResponse] = []
    for step in result.plan.steps:
        task = AgentTask(
            user_id=user.id,
            agent_name=step.agent,
            title=step.title[:256],
            status="done",
            payload=f"intent={result.intent}; tool={step.tool or ''}",
            result=(step.outcome or "")[:2000],
        )
        db.add(task)
        db.flush()
        subtasks.append(
            BrainSubtaskResponse(
                id=task.id, agent_name=task.agent_name, title=task.title, status=task.status
            )
        )
    db.commit()
    return BrainChatResponse(
        conversation_id=conversation.id,
        answer=result.answer,
        intent=result.intent,
        provider=result.provider,
        persona=persona,
        plan=result.plan.as_dict(),
        subtasks=subtasks,
        tools_used=result.tools_used,
        recalled_memories=[
            MemoryResponse(
                id=entry["id"],
                persona=entry["persona"],
                kind=entry["kind"],
                title=entry["title"],
                content=entry["content"],
                project_id=entry.get("project_id"),
                created_at=entry.get("created_at"),
                updated_at=entry.get("updated_at"),
            )
            for entry in result.recalled_memories
        ],
        recent_turns=result.recent_turns,
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    # Phase 8 (plan §5): one workspace manager per app instance. It
    # starts no browser until first use (lazy), and its profiles live
    # under settings.workspace_dir — outside the repo, never committed.
    workspace_manager = WorkspaceManager(base_dir=settings.workspace_dir)
    # Phase 11 (plan §10): the voice service is stateless — settings
    # live in the preferences table and are read per request.
    voice_service = VoiceService()
    # Phase 12 (plan §11): one integration service per app instance —
    # the registry, the last-test record per integration, and the
    # in-memory pending drafts for the two-step confirmation flow.
    integration_service = IntegrationService()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        init_db(settings)
        try:
            yield
        finally:
            workspace_manager.shutdown()

    app = FastAPI(
        title="UNIQUE AI",
        description="UNIQUE AI backend — Master Plan 1",
        version="0.8.0",
        lifespan=lifespan,
    )
    app.state.workspace_manager = workspace_manager
    app.state.integration_service = integration_service

    @app.get("/health")
    def health(db: SASession = Depends(get_db)):
        # Touch the database so /health proves the DB is reachable, not just
        # that the process is alive.
        db.execute(__import__("sqlalchemy").text("SELECT 1"))
        return {"status": "ok", "database": "ok"}

    @app.post("/api/auth/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
    def register(req: RegisterRequest, request: Request, db: SASession = Depends(get_db)):
        try:
            user = register_user(
                db,
                username=req.username,
                password=req.password,
                display_name=req.display_name,
                ip_address=_client_ip(request),
            )
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return user

    @app.post("/api/auth/login", response_model=LoginResponse)
    def login_route(req: LoginRequest, request: Request, db: SASession = Depends(get_db)):
        try:
            user, token = login(
                db,
                username=req.username,
                password=req.password,
                settings=settings,
                ip_address=_client_ip(request),
                user_agent=request.headers.get("user-agent"),
            )
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
        return LoginResponse(token=token, user=UserResponse.model_validate(user))

    @app.post("/api/auth/logout")
    def logout_route(
        request: Request,
        authorization: str | None = Header(default=None),
        db: SASession = Depends(get_db),
    ):
        token = ""
        if authorization and authorization.lower().startswith("bearer "):
            token = authorization[7:].strip()
        revoked = logout(db, token, ip_address=_client_ip(request))
        return {"logged_out": revoked}

    @app.get("/api/auth/me", response_model=UserResponse)
    def me(user: User = Depends(_current_user)):
        return user

    # --- Personas (Phase 4, plan §2) --------------------------------------

    def _persona_response(name: str, active: str) -> PersonaResponse:
        definition = get_persona(name)
        voice = definition.voice
        assert voice is not None  # every persona ships a voice config
        return PersonaResponse(
            name=definition.name,
            display_name=definition.display_name,
            gender=definition.gender,
            description=definition.description,
            languages=list(definition.languages),
            is_default=definition.is_default,
            is_active=definition.name == active,
            shared_memory=definition.shared_memory,
            coordinated_agents=list(definition.coordinated_agents),
            voice=PersonaVoiceResponse(
                gender=voice.gender,
                provider=voice.provider,
                voice_id=voice.voice_id,
                language=voice.language,
                fallback_provider=voice.fallback_provider,
                fallback_voice_id=voice.fallback_voice_id,
                rate=voice.rate,
                pitch=voice.pitch,
                volume=voice.volume,
                status=voice.status,
                implemented_in_phase=voice.implemented_in_phase,
            ),
        )

    @app.get("/api/personas", response_model=list[PersonaResponse])
    def list_personas_route(
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        active = get_active_persona(db, user.id)
        return [_persona_response(p.name, active) for p in list_personas()]

    @app.get("/api/personas/current", response_model=PersonaResponse)
    def current_persona_route(
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        active = get_active_persona(db, user.id)
        return _persona_response(active, active)

    @app.post("/api/personas/switch", response_model=SwitchPersonaResponse)
    def switch_persona_route(
        req: SwitchPersonaRequest,
        request: Request,
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        # Only the owner may switch the active persona.
        if not user.is_owner:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the owner may switch the active persona.",
            )
        name = (req.persona or "").strip().lower()
        if not is_valid_persona(name):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="persona must be 'unique' or 'unica'.",
            )
        previous = get_active_persona(db, user.id)
        active = set_active_persona(db, user.id, name)
        # Switching writes ONE preference row only — conversations,
        # messages and agent tasks are untouched (lossless by design).
        write_audit_log(
            db,
            event="persona_switch",
            user_id=user.id,
            detail=f"Active persona switched from {previous} to {active}.",
            ip_address=_client_ip(request),
        )
        return SwitchPersonaResponse(
            active_persona=active,
            display_name=get_persona(active).display_name,
            previous_persona=previous,
        )

    # --- Shared memory (Phase 5, plan §9) --------------------------------
    # All memory endpoints are owner-only (403 for a non-owner account).

    @app.get("/api/memory", response_model=list[MemoryResponse])
    def list_memories_route(
        persona: str | None = None,
        kind: str | None = None,
        limit: int = 100,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            rows = _memory_service(user, db).list_memories(
                persona=persona, kind=kind, limit=limit
            )
        except MemoryValidationError as exc:
            raise _memory_error_to_http(exc) from exc
        return [_memory_response(row) for row in rows]

    @app.post("/api/memory", response_model=MemoryResponse, status_code=status.HTTP_201_CREATED)
    def create_memory_route(
        req: MemoryCreateRequest,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            row = _memory_service(user, db).create_memory(
                content=req.content,
                kind=req.kind,
                persona=req.persona,
                title=req.title,
            )
        except MemoryValidationError as exc:
            raise _memory_error_to_http(exc) from exc
        return _memory_response(row)

    @app.get("/api/memory/search", response_model=MemorySearchResponse)
    def search_memory_route(
        q: str | None = None,
        persona: str | None = None,
        limit: int = 20,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        if not (q or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Query parameter 'q' must not be empty.",
            )
        try:
            result = _memory_service(user, db).search(q, persona=persona, limit=limit)
        except MemoryValidationError as exc:
            raise _memory_error_to_http(exc) from exc
        return MemorySearchResponse(
            query=q,
            memories=[MemorySearchHit(**hit) for hit in result["memories"]],
            messages=[MessageSearchHit(**hit) for hit in result["messages"]],
        )

    @app.patch("/api/memory/{memory_id}", response_model=MemoryResponse)
    def update_memory_route(
        memory_id: int,
        req: MemoryUpdateRequest,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            row = _memory_service(user, db).update_memory(
                memory_id,
                title=req.title,
                content=req.content,
                kind=req.kind,
                persona=req.persona,
            )
        except (MemoryNotFound, MemoryValidationError) as exc:
            raise _memory_error_to_http(exc) from exc
        return _memory_response(row)

    @app.delete("/api/memory/{memory_id}")
    def delete_memory_route(
        memory_id: int,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            _memory_service(user, db).delete_memory(memory_id)
        except MemoryNotFound as exc:
            raise _memory_error_to_http(exc) from exc
        return {"deleted": memory_id}

    @app.get("/api/memory/conversations", response_model=list[ConversationSummaryResponse])
    def list_conversations_route(
        limit: int = 50,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        return [
            ConversationSummaryResponse(**entry)
            for entry in _memory_service(user, db).list_conversations(limit=limit)
        ]

    @app.get("/api/memory/conversations/{conversation_id}", response_model=ConversationDetailResponse)
    def get_conversation_route(
        conversation_id: int,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            detail = _memory_service(user, db).get_conversation(conversation_id)
        except MemoryNotFound as exc:
            raise _memory_error_to_http(exc) from exc
        return ConversationDetailResponse(**detail)

    @app.get("/api/memory/preferences", response_model=list[PreferenceResponse])
    def list_preferences_route(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        return [
            PreferenceResponse(key=row.key, value=row.value)
            for row in _memory_service(user, db).list_preferences()
        ]

    @app.put("/api/memory/preferences/{key}", response_model=PreferenceResponse)
    def set_preference_route(
        key: str,
        req: PreferenceSetRequest,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            row = _memory_service(user, db).set_preference(key, req.value)
        except MemoryValidationError as exc:
            raise _memory_error_to_http(exc) from exc
        return PreferenceResponse(key=row.key, value=row.value)

    @app.get("/api/memory/projects/{project_id}/notes", response_model=list[MemoryResponse])
    def list_project_notes_route(
        project_id: int,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            rows = _memory_service(user, db).list_project_notes(project_id)
        except MemoryNotFound as exc:
            raise _memory_error_to_http(exc) from exc
        return [_memory_response(row) for row in rows]

    @app.post("/api/memory/projects/{project_id}/notes", response_model=MemoryResponse, status_code=status.HTTP_201_CREATED)
    def add_project_note_route(
        project_id: int,
        req: ProjectNoteCreateRequest,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            row = _memory_service(user, db).add_project_note(
                project_id,
                content=req.content,
                title=req.title,
                persona=req.persona,
            )
        except (MemoryNotFound, MemoryValidationError) as exc:
            raise _memory_error_to_http(exc) from exc
        return _memory_response(row)

    @app.get("/api/memory/agent-tasks", response_model=list[AgentTaskResponse])
    def list_agent_tasks_route(
        agent: str | None = None,
        status: str | None = None,
        limit: int = 50,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        rows = _memory_service(user, db).agent_task_history(
            agent_name=agent, status=status, limit=limit
        )
        return [
            AgentTaskResponse(
                id=row.id,
                agent_name=row.agent_name,
                title=row.title,
                status=row.status,
                payload=row.payload,
                result=row.result,
                created_at=_iso(row.created_at),
                updated_at=_iso(row.updated_at),
            )
            for row in rows
        ]

    @app.get("/api/memory/export")
    def export_memory_route(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        from security.audit import write_audit_log as _audit

        document = export_memory(db, user.id)
        _audit(
            db,
            "memory.export",
            user_id=user.id,
            detail=f"Memory exported ({len(document['memories'])} memories, "
            f"{len(document['conversations'])} conversations).",
        )
        return document

    @app.get("/api/memory/backup")
    def backup_memory_route(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        return make_backup(db, user.id)

    @app.post("/api/memory/import", response_model=ImportResponse)
    def import_memory_route(
        req: ImportRequest,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        payload = req.backup if req.backup is not None else req.data
        if payload is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Import body must include 'data' (an export document) or 'backup' (a backup envelope).",
            )
        try:
            result = import_memory(db, user.id, payload, mode=req.mode)
        except MemoryValidationError as exc:
            raise _memory_error_to_http(exc) from exc
        except MemoryDecryptionError as exc:
            raise _memory_error_to_http(exc) from exc
        return ImportResponse(**result)

    # --- Seven agents (Phase 6, plan §3) --------------------------------
    # Roster/history reads need any authenticated user (scoped to their
    # own tasks); creating and reassigning tasks are owner-only.

    @app.get("/api/agents", response_model=list[AgentResponse])
    def list_agents_route(
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        return [
            AgentResponse(**entry)
            for entry in _agents_service(user, db, settings).agents_with_status()
        ]

    @app.post("/api/agents/tasks/{task_id}/reassign", response_model=AgentTaskRunResponse)
    def reassign_task_route(
        task_id: int,
        req: ReassignRequest,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        service = _agents_service(user, db, settings)
        try:
            row = service.reassign(task_id, req.to_agent)
        except AgentNotFound as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except AgentValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return AgentTaskRunResponse(**task_to_dict(row))

    @app.get("/api/agents/{name}", response_model=AgentResponse)
    def get_agent_route(
        name: str,
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        definition = _agent_or_404(name)
        service = _agents_service(user, db, settings)
        info = service.status_for(definition.name)
        recent = service.task_history(agent_name=definition.name, limit=10)
        return AgentResponse(
            **definition.as_dict(
                status=info["status"], open_task_count=info["open_task_count"]
            ),
            recent_tasks=[_agent_task_response(row) for row in recent],
        )

    @app.get("/api/agents/{name}/tasks", response_model=list[AgentTaskResponse])
    def list_agent_tasks_by_agent_route(
        name: str,
        status: str | None = None,
        limit: int = 50,
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(name)
        service = _agents_service(user, db, settings)
        try:
            rows = service.task_history(agent_name=name, status=status, limit=limit)
        except AgentValidationError as exc:
            # NOTE: the query parameter is named `status`, shadowing the
            # imported `fastapi.status` module in this function — hence
            # the literal 400 here instead of status.HTTP_400_BAD_REQUEST.
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return [_agent_task_response(row) for row in rows]

    @app.post("/api/agents/{name}/task", response_model=AgentTaskRunResponse)
    def create_agent_task_route(
        name: str,
        req: AgentTaskCreateRequest,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(name)
        if req.persona is not None and not is_valid_persona(req.persona.strip().lower()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="persona must be 'unique' or 'unica'.",
            )
        service = _agents_service(user, db, settings)
        try:
            row = service.create_task(
                agent_name=name,
                title=req.title,
                detail=req.detail,
                capability=req.capability,
                persona=(req.persona or "unica").strip().lower(),
                is_owner=True,
            )
        except AgentValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return AgentTaskRunResponse(**task_to_dict(row))

    # --- Task distribution engine (Phase 7, plan §4) ---------------------
    # Distribution is owner-only; reads need any authenticated user and
    # are scoped to the caller's own distributed tasks. Execution is
    # synchronous inside the distribute call (no background worker yet
    # — see task_engine/engine.py); the parent row and every subtask row
    # are persisted in SQLite, so progress is queryable afterwards.

    def _distributed_task_response(
        engine: TaskEngine, row: DistributedTask
    ) -> DistributedTaskResponse:
        return DistributedTaskResponse(
            **distributed_task_to_dict(row, engine.subtasks_for(row.id))
        )

    @app.post("/api/tasks/distribute", response_model=DistributedTaskResponse)
    def distribute_task_route(
        req: DistributeRequest,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        if req.persona is not None and not is_valid_persona(req.persona.strip().lower()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="persona must be 'unique' or 'unica'.",
            )
        engine = TaskEngine(db, user.id, settings=settings)
        try:
            row = engine.distribute(
                req.request,
                persona=(req.persona or "unica").strip().lower(),
                is_owner=True,
            )
        except EngineValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        return _distributed_task_response(engine, row)

    @app.get("/api/tasks", response_model=list[DistributedTaskResponse])
    def list_distributed_tasks_route(
        limit: int = 50,
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        engine = TaskEngine(db, user.id, settings=settings)
        return [
            _distributed_task_response(engine, row)
            for row in engine.list_distributed_tasks(limit=limit)
        ]

    @app.get("/api/tasks/{task_id}", response_model=DistributedTaskResponse)
    def get_distributed_task_route(
        task_id: int,
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        engine = TaskEngine(db, user.id, settings=settings)
        try:
            row = engine.get_distributed_task(task_id)
        except DistributedTaskNotFound as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
            ) from exc
        return _distributed_task_response(engine, row)

    # --- Live browser workspaces (Phase 8, plan §5) ----------------------
    # All workspace endpoints are owner-only. A workspace reports what
    # its real browser actually shows: a login page is login_required,
    # a CAPTCHA/bot-check page is challenge_detected — never bypassed,
    # never faked.

    def _workspace_response(state: dict) -> WorkspaceResponse:
        return WorkspaceResponse(**state)

    def _workspace_error_to_http(exc: Exception) -> HTTPException:
        if isinstance(exc, WorkspaceValidationError):
            return HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            )
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        )

    @app.get("/api/workspaces", response_model=list[WorkspaceResponse])
    def list_workspaces_route(user: User = Depends(_current_owner)):
        return [
            _workspace_response(state)
            for state in workspace_manager.list_workspaces()
        ]

    @app.get("/api/workspaces/{agent}", response_model=WorkspaceResponse)
    def get_workspace_route(
        agent: str,
        user: User = Depends(_current_owner),
    ):
        _agent_or_404(agent)
        return _workspace_response(workspace_manager.status(agent))

    @app.post("/api/workspaces/{agent}/navigate", response_model=WorkspaceResponse)
    def navigate_workspace_route(
        agent: str,
        req: WorkspaceNavigateRequest,
        user: User = Depends(_current_owner),
    ):
        _agent_or_404(agent)
        try:
            state = workspace_manager.navigate(agent, req.url)
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        return _workspace_response(state)

    @app.post("/api/workspaces/{agent}/search", response_model=WorkspaceSearchResponse)
    def search_workspace_route(
        agent: str,
        req: WorkspaceSearchRequest,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(agent)
        if req.engine is not None and req.engine.strip().lower() not in (
            "duckduckgo",
            "bing",
            "wikipedia",
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="engine must be 'duckduckgo', 'bing' or 'wikipedia'.",
            )
        # NOVA (web search) / ORION (research) web tasks execute through
        # the agent's OWN real workspace; the real result titles/URLs
        # are stored on the agent task row (see
        # AgentService.run_web_search). One search only: the requested
        # engine, or the default chain when none was asked for.
        service = _agents_service(
            user, db, settings, workspace_manager=workspace_manager
        )
        try:
            row = service.run_web_search(
                agent,
                req.query,
                persona="unica",
                engine=(
                    req.engine.strip().lower() if req.engine else None
                ),
            )
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        except AgentValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        state = workspace_manager.status(agent)
        return WorkspaceSearchResponse(
            agent=agent.upper(),
            query=req.query.strip(),
            engine=state["results_engine"],
            status=state["status"],
            task_status=row.status,
            task_id=row.id,
            results=[
                WorkspaceSearchResult(**entry) for entry in state["results"]
            ],
            result_count=state["result_count"],
            current_url=state["current_url"],
            current_title=state["current_title"],
        )

    @app.get("/api/workspaces/{agent}/screenshot")
    def screenshot_workspace_route(
        agent: str,
        user: User = Depends(_current_owner),
    ):
        _agent_or_404(agent)
        try:
            png = workspace_manager.screenshot(agent)
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        return Response(content=png, media_type="image/png")

    @app.post("/api/workspaces/{agent}/close", response_model=WorkspaceResponse)
    def close_workspace_route(
        agent: str,
        user: User = Depends(_current_owner),
    ):
        _agent_or_404(agent)
        try:
            state = workspace_manager.close(agent)
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        return _workspace_response(state)

    # --- Core Brain (Phase 3, plan §8) -----------------------------------

    @app.get("/api/brain/providers", response_model=list[ProviderResponse])
    def list_providers(user: User = Depends(_current_user)):
        # describe_providers never includes any API key — only whether a
        # provider is configured and which one is active.
        return describe_providers(settings)

    @app.post("/api/brain/chat", response_model=BrainChatResponse)
    def brain_chat(
        req: BrainChatRequest,
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        # Resolve the answering persona: an explicit value selects that
        # persona (400 if unknown); when omitted, the user's ACTIVE persona
        # answers — UNICA by default, UNIQUE after a switch.
        if req.persona is not None:
            persona = req.persona.strip().lower()
            if not is_valid_persona(persona):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="persona must be 'unique' or 'unica'.",
                )
        else:
            persona = get_active_persona(db, user.id)
        # One brain turn — memory recall, provider call, persistence —
        # shared with the Phase 11 voice WebSocket (see _run_brain_chat_turn).
        return _run_brain_chat_turn(
            db, user, settings, req.message, persona,
            conversation_id=req.conversation_id,
        )

    # --- Voice conversation system (Phase 11, plan §10) ---------------
    # TTS: Edge TTS primary, Gemini fallback (honestly unconfigured
    # without a key), Piper local fallback (the voice that actually
    # speaks in this VM — Edge's WebSocket handshake is refused here).
    # STT: local faster-whisper. VAD: energy-based. The WebSocket
    # carries 16 kHz mono PCM16 from the browser mic and streams
    # transcript + reply audio back. See documentation/voice.md.

    def _voice_prefs(db: SASession, user_id: int) -> dict[str, str]:
        """Stored voice preference rows for one user."""
        return {
            row.key: row.value
            for row in MemoryService(db, user_id).list_preferences()
            if row.key.startswith("voice.")
        }

    def _voice_settings_response(persona: str, prefs: dict[str, str]) -> VoiceSettingsResponse:
        definition = get_persona(persona)
        voice = definition.voice
        assert voice is not None
        current = voice_service.get_settings(persona, prefs)
        return VoiceSettingsResponse(
            persona=definition.name,
            display_name=definition.display_name,
            voice_id=voice.voice_id,
            provider=voice.provider,
            fallback_provider=voice.fallback_provider,
            fallback_voice_id=voice.fallback_voice_id,
            rate=current.rate,
            volume=current.volume,
            pitch=current.pitch,
        )

    @app.get("/api/voice/status")
    def voice_status_route(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        return voice_service.status(_voice_prefs(db, user.id))

    @app.post("/api/voice/settings", response_model=VoiceSettingsResponse)
    def set_voice_settings_route(
        req: VoiceSettingsRequest,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        persona = (req.persona or "").strip().lower()
        if not is_valid_persona(persona):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="persona must be 'unique' or 'unica'.",
            )
        if req.rate is None and req.volume is None and req.pitch is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide at least one of 'rate', 'volume' or 'pitch'.",
            )
        prefs = _voice_prefs(db, user.id)
        try:
            updated = voice_service.update_settings(
                persona, prefs, rate=req.rate, volume=req.volume, pitch=req.pitch
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        memory_service = MemoryService(db, user.id)
        for key, value in updated.to_prefs().items():
            memory_service.set_preference(key, value)
        return _voice_settings_response(persona, _voice_prefs(db, user.id))

    @app.post("/api/voice/synthesize")
    async def synthesize_voice_route(
        req: VoiceSynthesizeRequest,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        text = (req.text or "").strip()
        if not text:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Text must not be empty.",
            )
        if len(text) > 5000:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Text must be at most 5000 characters.",
            )
        if req.persona is not None:
            persona = req.persona.strip().lower()
            if not is_valid_persona(persona):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="persona must be 'unique' or 'unica'.",
                )
        else:
            persona = get_active_persona(db, user.id)
        prefs = _voice_prefs(db, user.id)
        try:
            settings = voice_service.update_settings(
                persona, prefs, rate=req.rate, volume=req.volume, pitch=req.pitch
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        # Pull the FIRST chunk before answering: if every provider
        # fails, the client gets a real 502 naming the providers
        # instead of a 200 with an empty body.
        generator = voice_service.synthesize(settings, text)
        try:
            provider, media_type, first_chunk = await generator.__anext__()
        except StopAsyncIteration:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Synthesis returned no audio.",
            ) from None
        except (TTSError, VoiceProviderUnavailable) as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc

        async def _stream():
            yield first_chunk
            async for _provider, _media_type, chunk in generator:
                yield chunk

        return StreamingResponse(
            _stream(),
            media_type=media_type,
            headers={
                "X-Voice-Provider": provider,
                "X-Voice-Persona": persona,
            },
        )

    @app.websocket("/ws/voice")
    async def voice_websocket(
        websocket: WebSocket,
        db: SASession = Depends(get_db),
    ):
        # Browsers cannot set headers on a WebSocket handshake, so the
        # owner token travels in ?token=. The socket is accepted ONLY
        # after authentication (4401 unknown/expired token, 4403
        # non-owner) — an unauthenticated client never reaches the
        # conversation loop.
        token = websocket.query_params.get("token", "")
        user = get_user_from_token(db, token) if token else None
        if user is None:
            await websocket.close(code=4401)
            return
        if not user.is_owner:
            await websocket.close(code=4403)
            return
        await websocket.accept()

        prefs = _voice_prefs(db, user.id)
        active_persona = get_active_persona(db, user.id)
        # One conversation for the whole voice call — every spoken
        # turn appends to the same conversation row, exactly like a
        # typed chat (a new row per turn would fragment the history).
        voice_conversation_id: int | None = None

        async def _answer(text: str, persona_name: str) -> str:
            """One brain turn for a spoken utterance.

            Runs in a worker thread (the Core Brain is blocking) with
            the handler's own session, which the event loop does not
            touch while the thread runs — so the turn is persisted
            exactly like a typed chat turn. A brain failure is spoken
            as an honest apology, never as a fabricated answer.
            """
            nonlocal voice_conversation_id
            try:
                result = await asyncio.to_thread(
                    _run_brain_chat_turn,
                    db,
                    user,
                    settings,
                    text,
                    persona_name,
                    voice_conversation_id,
                )
                voice_conversation_id = result.conversation_id
                return result.answer
            except HTTPException:
                return "Sorry, I could not answer that right now."

        session = voice_service.new_session(
            active_persona, prefs, answer=_answer
        )

        async def _drain_audio():
            """Forward spoken-audio chunks to the browser as they arrive."""
            speaking_format: str | None = None
            while True:
                media_type, chunk = await session.audio_queue.get()
                if chunk is None:
                    speaking_format = None
                    await websocket.send_json(
                        {
                            "type": "audio_end",
                            "provider": session.speak_provider,
                            "media_type": media_type,
                        }
                    )
                    if session.last_error:
                        await websocket.send_json(
                            {"type": "error", "detail": session.last_error}
                        )
                        session.last_error = None
                    await websocket.send_json(
                        {"type": "state", "state": session.state}
                    )
                    continue
                if speaking_format != media_type:
                    speaking_format = media_type
                    await websocket.send_json(
                        {
                            "type": "audio_start",
                            "provider": session.speak_provider,
                            "media_type": media_type,
                        }
                    )
                await websocket.send_bytes(chunk)

        drain_task = asyncio.create_task(_drain_audio())
        try:
            await websocket.send_json(session.start_listening())
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    break
                if message.get("bytes") is not None:
                    for event in await session.feed_audio(message["bytes"]):
                        await websocket.send_json(event)
                    continue
                text = message.get("text")
                if text is None:
                    continue
                try:
                    data = json.loads(text)
                except ValueError:
                    await websocket.send_json(
                        {"type": "error", "detail": "Message must be JSON."}
                    )
                    continue
                if not isinstance(data, dict):
                    await websocket.send_json(
                        {"type": "error", "detail": "Message must be a JSON object."}
                    )
                    continue
                kind = data.get("type")
                if kind == "interrupt":
                    if await session.interrupt():
                        await websocket.send_json({"type": "interrupted"})
                        await websocket.send_json(
                            {"type": "state", "state": "listening"}
                        )
                elif kind == "start":
                    requested = (data.get("persona") or "").strip().lower()
                    if requested and is_valid_persona(requested):
                        await session.stop()
                        # The drain task is parked on the old session's
                        # queue — restart it for the new session.
                        drain_task.cancel()
                        await asyncio.gather(drain_task, return_exceptions=True)
                        session = voice_service.new_session(
                            requested, _voice_prefs(db, user.id), answer=_answer
                        )
                        drain_task = asyncio.create_task(_drain_audio())
                        await websocket.send_json(session.start_listening())
                    else:
                        await websocket.send_json(
                            {
                                "type": "error",
                                "detail": "persona must be 'unique' or 'unica'.",
                            }
                        )
                elif kind == "stop":
                    await websocket.send_json(await session.stop())
                    break
                else:
                    await websocket.send_json(
                        {
                            "type": "error",
                            "detail": f"Unknown message type {kind!r}.",
                        }
                    )
        except WebSocketDisconnect:
            pass
        finally:
            drain_task.cancel()
            try:
                await session.stop()
            except Exception:
                pass

    # --- Integrations (Phase 12, plan §11) ---------------------------
    # Owner-only. Statuses are honest by construction: the service
    # reports "connected" only after a live test succeeded, and
    # mutating actions exist ONLY as draft → confirm — there is no
    # direct send/publish endpoint to call by mistake.

    def _integration_error_to_http(exc: Exception) -> HTTPException:
        if isinstance(exc, IntegrationNotFound):
            return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
        if isinstance(exc, (DraftNotFound,)):
            return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
        if isinstance(exc, DraftNotPending):
            return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
        if isinstance(exc, NeedsCredentialsError):
            return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
        if isinstance(exc, UnsupportedActionError):
            return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        if isinstance(exc, IntegrationError):
            return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
        if isinstance(exc, ValueError):
            return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        raise exc

    @app.get("/api/integrations")
    def list_integrations_route(user: User = Depends(_current_owner)):
        return integration_service.list_integrations()

    @app.get("/api/integrations/{name}")
    def get_integration_route(
        name: str,
        user: User = Depends(_current_owner),
    ):
        try:
            return integration_service.detail(name)
        except Exception as exc:
            raise _integration_error_to_http(exc) from exc

    @app.post("/api/integrations/{name}/test")
    def test_integration_route(
        name: str,
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            result = integration_service.test(name)
        except Exception as exc:
            raise _integration_error_to_http(exc) from exc
        write_audit_log(
            db,
            event="integration.test",
            user_id=user.id,
            detail=f"Integration {name}: live test {result['status']}.",
            ip_address=_client_ip(request),
        )
        return result

    @app.post("/api/integrations/{name}/read")
    def read_integration_route(
        name: str,
        req: IntegrationReadRequest,
        user: User = Depends(_current_owner),
    ):
        if not (req.action or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide an 'action' (a read-only workflow).",
            )
        try:
            return integration_service.execute_read(name, req.action.strip(), req.params)
        except Exception as exc:
            raise _integration_error_to_http(exc) from exc

    @app.post("/api/integrations/{name}/draft")
    def draft_integration_route(
        name: str,
        req: IntegrationDraftRequest,
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        if not (req.action or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide an 'action' (a mutating workflow).",
            )
        if not isinstance(req.payload, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Payload must be a JSON object.",
            )
        try:
            draft = integration_service.create_draft(
                name, req.action.strip(), req.payload, owner_id=user.id
            )
        except Exception as exc:
            raise _integration_error_to_http(exc) from exc
        write_audit_log(
            db,
            event="integration.draft_created",
            user_id=user.id,
            detail=f"Integration {name}: draft {draft.id} created for {draft.action} (not sent — awaiting confirmation).",
            ip_address=_client_ip(request),
        )
        return {
            **draft.as_dict(),
            "requires_confirmation": True,
            "message": "Draft created — nothing was sent. Confirm it with POST /api/integrations/"
            f"{name}/confirm carrying draft_id {draft.id!r} to execute it.",
        }

    @app.post("/api/integrations/{name}/confirm")
    def confirm_integration_route(
        name: str,
        req: IntegrationConfirmRequest,
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        if not (req.draft_id or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide a 'draft_id' from a draft created for this integration.",
            )
        try:
            draft = integration_service.confirm_draft(
                name, req.draft_id.strip(), owner_id=user.id
            )
        except Exception as exc:
            raise _integration_error_to_http(exc) from exc
        write_audit_log(
            db,
            event="integration.confirmed",
            user_id=user.id,
            detail=f"Integration {name}: draft {draft.id} confirmed and executed ({draft.action}).",
            ip_address=_client_ip(request),
        )
        return draft.as_dict()

    @app.get("/api/integrations/{name}/drafts")
    def list_integration_drafts_route(
        name: str,
        user: User = Depends(_current_owner),
    ):
        try:
            integration_service.get(name)
        except Exception as exc:
            raise _integration_error_to_http(exc) from exc
        return integration_service.list_drafts(user.id)

    # --- System status + activity (Phase 9, plan §6 right panel / top bar)
    # Real readings only: stdlib resource data, live DB counts, live
    # provider flags, live workspace states. No invented numbers.
    @app.get("/api/system/status", response_model=SystemStatusResponse)
    def system_status(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        now = datetime.now(timezone.utc)
        active_sessions = (
            db.query(UserSession)
            .filter(
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > now,
            )
            .count()
        )
        counts = {
            "users": db.query(User).count(),
            "active_sessions": active_sessions,
            "audit_events": db.query(AuditLog).count(),
            "conversations": db.query(Conversation).count(),
            "memories": db.query(Memory).count(),
            "open_agent_tasks": db.query(AgentTask)
            .filter(AgentTask.status.in_(["pending", "running"]))
            .count(),
            "distributed_tasks": db.query(DistributedTask).count(),
        }
        db.execute(__import__("sqlalchemy").text("SELECT 1"))
        return SystemStatusResponse(
            status="ok",
            database="ok",
            resources=_system_resources(),
            counts=counts,
            providers=describe_providers(settings),
            secrets_encrypted=bool(settings.secret_key),
            workspaces=[
                {"agent": state.get("agent"), "status": state.get("status")}
                for state in workspace_manager.list_workspaces()
            ],
            features={
                "interactive_map": SystemFeatureResponse(
                    available=True,
                    phase=10,
                    note="Interactive MapLibre world map: city search, zoom/pan, markers, selected-city info.",
                ),
                "voice_conversation": SystemFeatureResponse(
                    available=True,
                    phase=11,
                    note="Streaming voice conversation: Edge TTS primary, Gemini fallback, Piper local fallback; faster-whisper STT; energy VAD; barge-in.",
                ),
                "integrations": SystemFeatureResponse(
                    available=True,
                    phase=12,
                    note="Eight official-API integrations (WhatsApp, Facebook, Instagram, TikTok, YouTube, Gmail, Drive, Calendar): honest needs-credentials / connected statuses, read workflows, and draft → confirm for every send/publish/delete. No credentials configured — all eight report needs-credentials until the owner adds them.",
                ),
            },
        )

    @app.get("/api/system/activity", response_model=list[ActivityEntryResponse])
    def system_activity(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
        limit: int = 20,
    ):
        # The security audit trail, newest first — the top bar's
        # notifications and the right panel's security status read this.
        rows = (
            db.query(AuditLog)
            .order_by(AuditLog.id.desc())
            .limit(max(1, min(limit, 100)))
            .all()
        )
        return [
            ActivityEntryResponse(
                id=row.id, event=row.event, detail=row.detail or "",
                created_at=_iso(row.created_at),
            )
            for row in rows
        ]

    # --- Desktop dashboard (Phase 9, plan §6) ---------------------------
    # The dashboard is plain HTML/CSS/JS in frontend/ (no build step, no
    # npm, no dist to go stale). Served as explicit file routes — NOT a
    # StaticFiles mount — so unknown /api paths still return a real 404
    # instead of the dashboard page.
    _frontend_dir = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend"
    )

    @app.get("/", include_in_schema=False)
    def dashboard_index():
        return FileResponse(os.path.join(_frontend_dir, "index.html"))

    @app.get("/app.js", include_in_schema=False)
    def dashboard_script():
        return FileResponse(
            os.path.join(_frontend_dir, "app.js"),
            media_type="application/javascript",
        )

    @app.get("/styles.css", include_in_schema=False)
    def dashboard_styles():
        return FileResponse(
            os.path.join(_frontend_dir, "styles.css"), media_type="text/css"
        )

    # Phase 10 (plan §7): the MapLibre GL JS library is VENDORED under
    # frontend/vendor/ (no CDN dependency at runtime). Only these two
    # exact files are served — no open directory listing, and unknown
    # /api paths still 404 (see tests/test_map.py).
    @app.get("/vendor/maplibre-gl.js", include_in_schema=False)
    def dashboard_maplibre_js():
        return FileResponse(
            os.path.join(_frontend_dir, "vendor", "maplibre-gl.js"),
            media_type="application/javascript",
        )

    @app.get("/vendor/maplibre-gl.css", include_in_schema=False)
    def dashboard_maplibre_css():
        return FileResponse(
            os.path.join(_frontend_dir, "vendor", "maplibre-gl.css"),
            media_type="text/css",
        )

    return app


app = create_app()
