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

Phase 13 (security + Master Lock, plan §12) adds:
- GET/POST /api/security/agents/{agent}/permissions — per-agent
  permission matrix (owner-only); GET /api/security/agents — all seven
- GET  /api/security/audit — paginated, filterable audit trail
- GET  /api/security/backup — full-app encrypted backup (memory +
  permissions + voice settings + integration metadata, never secret
  values); POST /api/security/restore — needs confirm=true + the
  backup's own id, merge/replace stated explicitly
- POST /api/security/emergency-stop — closes all workspaces, halts
  the task engine, locks the app (mutating APIs then refuse 423);
  POST /api/security/unlock — owner-only release
- GET  /api/security/status — the Master Lock state
- GET/POST /api/security/biometrics/* — optional WebAuthn platform
  authenticator enrolment + verification as a second factor
- POST /api/workspaces/close-all — closes all seven workspaces,
  needs confirm=true
- DELETE /api/memory/conversations/{id} — needs ?confirm=true
Every destructive endpoint needs an explicit confirmation, and every
sensitive action writes an audit row. An agent context (requests
carrying an ``X-Agent-Name`` header) can never touch any
``/api/security/*`` endpoint — agents must never change their own
permissions or disable the owner's security controls.

Master Plan 2 v3, Phase 2 (cloud base — reordered, user decision 8)
adds the versioned server surface under ``/api/v1/...``:
- GET  /api/v1/status — API version, app version, database backend
  (SQLite local / PostgreSQL cloud), schema version, cloud-provider
  statuses, Master Lock state. The versioned boundary for the new
  client–server split (v3 §1/§9): the server owns AI orchestration,
  agents, accounts, shared memory, DB, sync, background tasks,
  scheduling, API integrations and security; the client keeps UI,
  personalities, agent selection, voice controls, local settings,
  offline cache, local tasks, notifications and PWA. NO secret keys
  ever live in the client.
- GET  /api/v1/cloud/status — the free-infrastructure position
  (Cloudflare Pages/Workers, Neon Free Postgres, R2, Gemini
  Flash-Lite, GitHub, UptimeRobot): each ``configured`` or
  ``needs-credentials``; free servers sleep, NO true 24/7 on free.
- GET  /api/v1/cloud/wake?url=… — measure one wake (T-25).
- GET/POST /api/v1/sync/* — change history, push, conflict
  resolution, restore a superseded version, offline queue (T-24/T-27).
- GET/DELETE /api/v1/sessions + /api/v1/devices — per-device sessions
  (list, revoke one session, revoke one device) (T-2).
- POST /api/v1/account/delete/request|confirm|cancel + GET status —
  two-step account deletion: re-authentication + explicit final
  approval (v3 §23, T-23). Backend only; the UI comes in Phase 3.
- GET  /api/v1/personas, GET /api/v1/personas/current,
  POST /api/v1/personas/switch — the persona surface, versioned
  (Master Plan 2 v3, Phase 4, v3 §3, T-3/T-4): both personas with
  their configured voice IDs, which is active (= the current
  default, the user's last preference), and the owner-only switch.
  The v1 switch writes the same ``active_persona`` preference the
  Plan 1 ``/api/personas/switch`` writes — ONE source of truth, no
  second store. First run with no preference: UNICA answers.
Master Plan 2 v3, Phase 5 (seven agents + Central Agent Controller,
v3 §4/§5, supplement §1/§4/§5/§6) adds the versioned agent surface
under ``/api/v1/...`` — over the REUSED Plan 1 agent machinery
(agents/roster, agents/service, core_brain planning/brain, the Phase 7
task engine, the Phase 8 workspaces, Phase 13 permissions/lock):
- GET  /api/v1/agents — the seven agents with lifecycle state
  (running/paused/stopped), live workspace, permissions, workload
- GET  /api/v1/agents/{name} — one agent in full, with recent tasks
- POST /api/v1/agents/{name}/start|pause|resume|stop — owner-only
  lifecycle control (stop needs confirm=true); paused/stopped agents
  take no new work (409); invalid transitions → 409
- GET  /api/v1/controller/routing — routing table (intent/capability
  → specialist → permission) + the stated retry limit (1)
- POST /api/v1/controller/decompose — understand + decompose a
  request into steps with the right agents, without running it
- POST /api/v1/controller/tasks (201) — submit to the Controller:
  decompose, distribute by workload, bounded retry (1 reassignment),
  result verification, one unified answer back to the persona
- GET  /api/v1/controller/tasks (+/{id}) — tasks with progress,
  plan, verification and handoffs
- GET  /api/v1/controller/handoffs — the handoff trace (audit-backed)
- GET  /api/v1/controller/tools + POST /api/v1/controller/tools/{tool}/call
  — the permission-checked tool registry (supplement §5)
- POST /api/v1/controller/restore — restart restore on demand (also
  runs automatically at app startup for every user)
- POST /api/security/emergency-stop now also stops all seven agents
  (persisted; they stay stopped after unlock until the owner starts
  them again).
All existing ``/api/...`` routes keep working unchanged — the v1
surface is additive, never a breaking rename.
Master Plan 2 v3, Phase 8 (Study Studio, four studios, map, Side
Browser, v3 §11/§12/§13/§14) adds the versioned studio surface under
``/api/v1/studios/*``, ``/api/v1/study/*``, ``/api/v1/map/*`` and
``/api/v1/side-browser/*`` — real files on disk per user (no new DB
table), Quran/hadith from their live sources with authentic citations,
the no-lie Study Studio (answers only from verified source text), the
verified major-cities layer + straight-line routes, and the user's own
isolated Side Browser workspace. The voice ``open_studio`` command is
live for every target from Phase 8.

Master Plan 2 v3, Phase 10 (Windows, Chromebook and other platform
compatibility, v3 §19, T-1/T-26/T-37) adds the versioned platform
surface under ``/api/v1/platforms/*`` — the corrected §19 order
(Chromebook PWA first, amendments §A), platform detection from the
user-agent + Electron environment, the Electron version record
(35.7.5 adopted as the tested version for the Linux build only —
amendments §E decision 7), install guidance per platform, and the
T-26 five-number size measurements with an honest status per number
(measured / documented / untested / not-applicable). Windows 7 is
excluded, not unknown. No platform is claimed working without being
built and launched; untested-on-device is labelled, never passed.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import sys
import time
from typing import Any

from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect, status
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session as SASession

# Allow running from the repo root without installing the package.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.settings import Settings, get_settings
from core_brain.brain import BrainError, CoreBrain
from core_brain.providers import describe_providers, provider_chain
from agents.roster import get_agent as get_agent_definition
from agents.roster import is_valid_agent
from agents.control import (
    AgentControlTransitionError,
    AgentNotRunnable,
    agent_states,
    get_agent_state,
    set_agent_state,
    stop_all_agents,
)
from agents.service import (
    AgentLocked,
    AgentNotFound,
    AgentPermissionDenied,
    AgentService,
    AgentValidationError,
    task_to_dict,
)
from agents.tool_registry import (
    PermissionCheckedToolRegistry,
    ToolCallFailed,
    ToolNotFound,
    ToolPermissionDenied,
    ToolTimeout,
    list_tool_entries,
)
from controller.service import (
    AgentController,
    ControllerNotFound,
    ControllerValidationError,
    restore_interrupted_tasks,
    routing_table,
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
    WebAuthnCredential,
)
from database.session import get_db, init_db
from task_engine.engine import (
    DistributedTaskNotFound,
    EngineLockedError,
    EngineValidationError,
    TaskEngine,
    TaskEngineError,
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
from personalities import (
    detect_name_invocation,
    get_persona,
    is_valid_persona,
    list_personas,
)
from personalities.service import get_active_persona, set_active_persona
from security.audit import write_audit_log
from security.auth import AuthError, get_user_from_token, login, logout, register_user
from security.backup import (
    BackupValidationError,
    build_full_backup,
    restore_full_backup,
)
from security.lock import AppLockedError, is_locked, lock_app, lock_state, unlock_app
from security.permissions import (
    PERMISSION_DESCRIPTIONS,
    PERMISSION_LABELS,
    PERMISSIONS,
    PermissionValidationError,
    deny_audit,
    get_agent_permissions,
    get_permissions,
    has_permission,
    permission_for_capability,
    set_agent_permissions,
)
from security.webauthn import (
    AUDIT_BIOMETRIC_ENROLLED,
    AUDIT_BIOMETRIC_REMOVED,
    AUDIT_BIOMETRIC_VERIFIED,
    ChallengeStore,
    WebAuthnError,
    authentication_options,
    b64url_decode,
    registration_options,
    verify_assertion,
    verify_registration,
)
from browser.manager import (
    USER_WORKSPACE_NAME,
    WorkspaceError,
    WorkspaceManager,
    WorkspaceValidationError,
    _safe_filename,
)
from studios import documents as studio_documents
from studios import games as studio_games
from studios import islamic as studio_islamic
from studios import library as studio_library
from studios import media as studio_media
from studios import side_browser as studio_side_browser
from studios import study as studio_study
from studios.common import StudioError, StudioNotFound, StudioUnavailable
from voice.commands import open_studio_event, parse_voice_command
from world_map import tools as map_tools
from cloud.providers import free_tier_summary, provider_statuses
from cloud.wake import describe_sleep_behaviour, measure_wake
from database.migrations import SCHEMA_VERSION, get_schema_version
from database.providers import describe_database
from database.sync import (
    SyncConflict,
    SyncError,
    change_to_dict,
    drain_queue,
    enqueue_offline,
    list_history,
    push_change,
    queue_to_dict,
    resolve_conflict,
    restore_version,
)
from security.account_deletion import (
    AccountDeletionError,
    cancel_deletion,
    confirm_deletion,
    deletion_status,
    request_deletion,
)
from security.devices import list_devices, list_sessions, revoke_device, revoke_session
from voice.alarm import AlarmService, alarm_to_dict
from voice.errors import TTSError, VoiceProviderUnavailable
from voice.offline import describe_offline
from voice.service import VoiceService
from voice.wakeword import WAKE_WORD
from integrations.base import (
    IntegrationError,
    NeedsCredentialsError,
    UnsupportedActionError,
    bind_key_resolver as bind_integration_key_resolver,
)
from integrations.service import (
    DraftNotFound,
    DraftNotPending,
    IntegrationNotFound,
    IntegrationService,
)
# Master Plan 2 v3, Phase 9 (integrations, security, privacy):
# per-person encrypted API keys, the model-provider registry, and
# the privacy export + post-deletion scan.
from providers.registry import ProviderRegistry, bind_key_resolver as bind_provider_key_resolver
from core_brain.providers.base import ChatMessage as ProviderChatMessage, ProviderError
from security.api_keys import (
    ApiKeyError,
    delete_api_key,
    get_api_key_value,
    list_api_keys,
    resolve_key_for_env,
    rotate_api_key,
    store_api_key,
    validate_provider,
)
from security.privacy import (
    RETENTION_STATEMENT,
    export_all_user_data,
    verify_deletion,
)

# Master Plan 2 v3, Phase 10 (platforms, §19): the platform matrix,
# detection, Electron version record and T-26 size measurements.
from platforms import (
    ELECTRON_RECORD,
    PLATFORMS,
    detect_platform,
    get_platform,
    installed_electron_version,
    measure_sizes,
    platform_order,
)
# Master Plan 2 v3, Phase 11 (performance, §21/§22, T-9): resource
# profiles, light mode, model selection, background throttling.
from performance.profiles import describe_profile, select_whisper_model
from performance.throttle import BackgroundThrottle
from voice.stt import WhisperSTT


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1)
    display_name: str = Field(default="", max_length=128)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1)
    # Phase 2 (cloud base): tag the session with its device so the
    # owner can list/revoke per device. Identifiers, not secrets.
    device_id: str | None = Field(default=None, max_length=128)
    device_name: str | None = Field(default=None, max_length=128)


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
    # Optional: when omitted, the user's ACTIVE persona answers — the
    # last preference (first-run default UNICA until switched). An
    # explicit value selects that persona for this turn only.
    # A message that names the other assistant (MP2 Phase 4,
    # ``personalities/invocation.py``) also reaches it: a switch
    # request ("switch to UNIQUE") changes the stored default, a
    # leading address ("UNIQUE, …") answers for this turn only.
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


class VoiceSynthesizeWithLipsyncRequest(BaseModel):
    # Same 400-not-422 rule as VoiceSynthesizeRequest: text validated
    # manually in the handler. Phase 13 (re-audit item 8).
    text: str = Field(default="")
    persona: str | None = Field(default=None, max_length=16)
    emotion: str | None = Field(default=None, max_length=32)


class VoiceSynthesizeWithLipsyncResponse(BaseModel):
    provider: str | None
    media_type: str | None
    audio_base64: str
    muted: bool
    visemes: list[dict]
    duration_s: float
    emotion: str
    expression: dict


class VoiceSettingsRequest(BaseModel):
    persona: str = Field(default="", max_length=16)
    rate: float | None = None
    volume: float | None = None
    pitch: float | None = None
    # Phase 13 (re-audit item 76): mute is validated manually (Any, not
    # bool) so a string like "yes" is a 400, not a silent Pydantic
    # coercion to True — same rule as WakeWordRequest below.
    muted: Any = None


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
    muted: bool


# --- Master Plan 2 v3, Phase 7 (voice, wake word, alarm, offline) -----
# Request/response shapes for the versioned voice surface. Bad input is
# a 400, not a 422 — the voice API promises 400 for bad input (same
# rule as VoiceSettingsRequest / VoiceSynthesizeRequest above).


class WakeWordRequest(BaseModel):
    # Validated manually (not as bool/str) so bad input is a 400, not
    # a 422 — Pydantic would coerce "yes" to True before the service
    # ever saw it. Same rule as VoiceSettingsRequest above.
    enabled: Any = None
    persona: Any = None


class WakeWordResponse(BaseModel):
    wake_word: str
    enabled: bool
    persona: str


class AlarmCreateRequest(BaseModel):
    # Voice form: free text ("الارم لگا دو، صبح سات بجے، کام کے لیے").
    text: str | None = Field(default=None, max_length=500)
    # Manual form: an ISO-8601 fire time + purpose.
    fire_at: str | None = Field(default=None, max_length=64)
    purpose: str | None = Field(default=None, max_length=500)
    persona: str | None = Field(default=None, max_length=16)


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
    # Phase 6 (v3 §6): shared results, downloads, uploads, last read.
    shared_results: list[dict] = []
    downloads: list[str] = []
    uploads: list[str] = []
    last_read: dict = {}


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


# --- Master Plan 2 v3, Phase 6 (per-agent live browser workspaces) ---
# Versioned workspace surface over the reused Plan 1 manager. Reads
# need any owner; mutations need _mutating_owner (423 under Master
# Lock) and the target agent's "browse" permission via
# _workspace_browse_allowed (agent contexts may only drive their OWN
# workspace). Unknown agent → 404, bad input → 400, browser failure
# → 502. The old /api/workspaces/* routes are untouched.


class WorkspaceReadResponse(BaseModel):
    agent: str
    url: str
    title: str
    text: str
    status: str


class WorkspaceFillFieldRequest(BaseModel):
    selector: str = Field(default="")
    value: str = Field(default="")


class WorkspaceFillRequest(BaseModel):
    # Validated manually (not with min_length) so bad input is a 400,
    # not a 422. ``confirm`` must be literally true before any submit
    # happens — a form submit is a sensitive action (v3 §6).
    fields: list[WorkspaceFillFieldRequest] = Field(default_factory=list)
    submit_selector: str | None = Field(default=None)
    confirm: bool = False


class WorkspaceFillResponse(BaseModel):
    agent: str
    url: str
    title: str
    filled: int
    submitted: bool
    status: str


class WorkspaceDownloadRequest(BaseModel):
    url: str = Field(default="")
    filename: str | None = Field(default=None, max_length=255)


class WorkspaceDownloadResponse(BaseModel):
    agent: str
    url: str
    name: str
    filename: str
    size_bytes: int


class WorkspaceUploadResponse(BaseModel):
    agent: str
    filename: str
    size_bytes: int


class WorkspaceAttachRequest(BaseModel):
    selector: str = Field(default="")
    filename: str = Field(default="")


class WorkspaceAttachResponse(BaseModel):
    agent: str
    selector: str
    filename: str
    size_bytes: int


class WorkspaceWorkflowStepRequest(BaseModel):
    action: str = Field(default="")
    url: str | None = Field(default=None)
    query: str | None = Field(default=None)
    engine: str | None = Field(default=None, max_length=16)
    fields: list[WorkspaceFillFieldRequest] = Field(default_factory=list)
    submit_selector: str | None = Field(default=None)
    confirm: bool = False


class WorkspaceWorkflowRequest(BaseModel):
    steps: list[WorkspaceWorkflowStepRequest] = Field(default_factory=list)


class WorkspaceWorkflowResponse(BaseModel):
    agent: str
    status: str
    steps: list[dict] = []
    completed: int
    failed_step: int | None = None
    error: str | None = None


class WorkspaceShareRequest(BaseModel):
    to_agent: str = Field(default="")
    note: str | None = Field(default=None, max_length=500)


class WorkspaceShareResponse(BaseModel):
    agent: str
    from_agent: str
    note: str
    shared_results_count: int


# --- Master Plan 2 v3, Phase 8: studios + Study Studio + map + Side
# Browser request bodies (v3 §11/§12/§13/§14) -------------------------

class DocumentCreateRequest(BaseModel):
    kind: str = Field(default="cv", max_length=16)
    title: str = Field(..., max_length=200)
    template_id: str | None = Field(default=None, max_length=64)
    fields: dict = Field(default_factory=dict)
    chapters: list[dict] = Field(default_factory=list)
    study_context: dict | None = None
    source: dict | None = None


class DocumentUpdateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    fields: dict | None = None
    chapters: list[dict] | None = None


class GameCreateRequest(BaseModel):
    idea: str = Field(..., max_length=2000)
    mode: str | None = Field(default=None, max_length=16)
    difficulty: str = Field(default="Normal", max_length=16)
    title: str | None = Field(default=None, max_length=80)


class MediaResizeRequest(BaseModel):
    width: int = Field(default=640)
    height: int = Field(default=360)


class StudyAskRequest(BaseModel):
    question: str = Field(..., max_length=2000)
    level_id: str | None = Field(default=None, max_length=16)
    class_num: int | None = None
    subject_id: str | None = Field(default=None, max_length=32)
    source_text: str | None = Field(default=None, max_length=50000)
    book_id: str | None = Field(default=None, max_length=128)


class StudyRevisionPlanRequest(BaseModel):
    exam_month: int = Field(...)
    exam_day: int = Field(...)
    topics: list[str] = Field(default_factory=list)


class StudyPracticeRequest(BaseModel):
    source_text: str = Field(..., max_length=50000)
    count: int = Field(default=5)


class StudyExamRequest(BaseModel):
    label: str = Field(..., max_length=200)
    month: int = Field(...)
    day: int = Field(...)
    subject: str | None = Field(default=None, max_length=32)


class LibraryAskRequest(BaseModel):
    question: str = Field(..., max_length=2000)
    book_id: str | None = Field(default=None, max_length=128)
    class_label: str | None = Field(default=None, max_length=16)
    subject: str | None = Field(default=None, max_length=64)


class AssignmentCreateRequest(BaseModel):
    title: str = Field(..., max_length=200)
    level_id: str | None = Field(default=None, max_length=16)
    class_num: int | None = None
    subject_id: str | None = Field(default=None, max_length=32)
    topic: str | None = Field(default=None, max_length=200)
    student_name: str | None = Field(default=None, max_length=128)
    roll: str | None = Field(default=None, max_length=64)
    source: dict | None = None


class MapRouteRequest(BaseModel):
    from_place: dict = Field(...)
    to_place: dict = Field(...)


class SideBrowserShareRequest(BaseModel):
    to_agent: str = Field(default="")
    note: str | None = Field(default=None, max_length=500)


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


# --- Master Plan 2 v3, Phase 5 (seven agents + Controller) ------------
class V1AgentResponse(BaseModel):
    """One agent on the versioned surface: identity + scope (from the
    roster), lifecycle state (running/paused/stopped), live workload,
    its own workspace, and its own permission set."""

    name: str
    specialty: str
    specialty_capability: str
    description: str
    capabilities: list[str]
    # idle/working while running; "paused"/"stopped" while halted.
    status: str
    control_state: str
    open_task_count: int
    workspace: dict = {}
    permissions: dict[str, bool] = {}
    recent_tasks: list[AgentTaskResponse] = []


class AgentControlRequest(BaseModel):
    """Lifecycle actions. ``confirm`` is required ONLY for stop
    (halting an agent); start/pause/resume accept an empty body."""

    confirm: bool = False


class ControllerPlanStepResponse(BaseModel):
    index: int | None = None
    title: str
    agent: str
    depends_on: list[int] = []
    status: str = ""


class ControllerTaskResponse(DistributedTaskResponse):
    """A Controller task: the distributed task + its plan steps, the
    result verification before delivery, the handoffs that happened
    on it, and the stated retry limit."""

    plan: list[ControllerPlanStepResponse] = []
    verification: dict = {}
    handoffs: list[dict] = []
    retry_limit: int = 1
    max_attempts_per_subtask: int = 2


class HandoffResponse(BaseModel):
    id: int
    event: str
    task_id: int | None = None
    distributed_task_id: int | None = None
    from_agent: str
    to_agent: str
    reason: str = ""
    detail: str = ""
    created_at: str | None = None


class ControllerSubmitRequest(BaseModel):
    # Validated manually (not with min_length) so bad input is a 400,
    # not a 422 — the controller API promises 400 for bad input.
    request: str = Field(default="")
    persona: str | None = Field(default=None, max_length=16)


class DecomposeRequest(BaseModel):
    request: str = Field(default="")


class ToolCallRequest(BaseModel):
    # Optional: which agent the call is for (its permission is then
    # required). An X-Agent-Name header, when present, wins and must
    # match this value.
    agent: str | None = Field(default=None, max_length=16)
    args: dict = Field(default_factory=dict)


class ToolCallResponse(BaseModel):
    tool: str
    agent: str | None = None
    result: str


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
    locked: bool = False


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


class ApiKeyStoreRequest(BaseModel):
    """Store / rotate one per-person API key (Master Plan 2 v3,
    Phase 9). Validated manually so bad input is a 400, not a 422.
    The value is encrypted server-side and NEVER returned."""
    provider: str = Field(default="")
    value: str = Field(default="")


class ProviderChatRequest(BaseModel):
    """One chat through the provider registry, with fallback
    (supplement §2). ``provider`` selects the primary; ``fallbacks``
    names the explicitly allowed fallbacks (the mock is never an
    implicit fallback)."""
    message: str = Field(default="")
    provider: str | None = Field(default=None, max_length=32)
    fallbacks: list[str] = Field(default_factory=list)


class ConfirmActionRequest(BaseModel):
    """Explicit confirmation for a destructive / sensitive action
    (Phase 13, plan §12). ``confirm`` must be literally true — an
    absent or false value refuses the action."""

    confirm: bool = False


class AgentPermissionsRequest(BaseModel):
    permissions: dict = Field(default_factory=dict)
    confirm: bool = False


class SecurityRestoreRequest(BaseModel):
    backup: dict | None = None
    mode: str = Field(default="merge", max_length=16)
    confirm: bool = False
    backup_id: str = Field(default="", max_length=64)


class BiometricRegisterBeginRequest(BaseModel):
    name: str = Field(default="", max_length=128)


class BiometricRegisterCompleteRequest(BaseModel):
    credential: dict = Field(default_factory=dict)
    name: str = Field(default="", max_length=128)


class BiometricAuthenticateCompleteRequest(BaseModel):
    assertion: dict = Field(default_factory=dict)


# --- Master Plan 2 v3, Phase 2 (cloud base): /api/v1/* ----------------
# Versioned server surface for the client–server split. All new
# server capabilities live here; the unversioned /api/... routes
# above keep working unchanged.


class ApiV1StatusResponse(BaseModel):
    api_version: str
    app_version: str
    database: dict
    schema_version: int
    cloud: dict
    locked: bool


class SyncPushRequest(BaseModel):
    entity_type: str = Field(default="", max_length=64)
    entity_id: str = Field(default="", max_length=128)
    operation: str = Field(default="update", max_length=16)
    payload: dict = Field(default_factory=dict)
    origin_device_id: str | None = Field(default=None, max_length=128)


class SyncConflictResolveRequest(BaseModel):
    resolution: str = Field(default="", max_length=16)


class AccountDeleteRequestBody(BaseModel):
    password: str = Field(default="", max_length=512)
    reason: str = Field(default="", max_length=1000)


class AccountDeleteConfirmBody(BaseModel):
    password: str = Field(default="", max_length=512)
    confirm: bool = False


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


# --- Phase 13 (plan §12): Master Lock + agent-context enforcement -----
# A request carrying an ``X-Agent-Name`` header is an AGENT acting, not
# the owner directly. Agent contexts are refused outright on every
# security endpoint and on settings/persona/account surfaces, and on
# the action surfaces they must hold the permission for that action.
# The owner acting directly (no header) is never permission-checked —
# the owner owns the app.

def _mutating_owner(
    user: User = Depends(_current_owner),
    db: SASession = Depends(get_db),
) -> User:
    """Owner-only dependency for MUTATING endpoints: while the Master
    Lock is on, every mutation refuses with HTTP 423. Reads, logout,
    emergency-stop (re-assert) and unlock are exempt — they use
    ``_current_owner`` directly."""
    if is_locked(db, user.id):
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail=(
                "UNIQUE AI is locked (Master Lock). Unlock it from the "
                "Security panel before making changes."
            ),
        )
    return user


def _agent_header(request: Request) -> str | None:
    """The agent name from ``X-Agent-Name``, or None (owner acting
    directly). An unknown agent name is a 400, not a silent pass."""
    value = (request.headers.get("x-agent-name") or "").strip().upper()
    if not value:
        return None
    if not is_valid_agent(value):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown agent {value!r} in X-Agent-Name.",
        )
    return value


def _reject_agent_context(request: Request, db: SASession, user: User, what: str) -> None:
    """Refuse an agent context on a surface agents may never touch
    (security controls, settings, persona switching, account actions).
    Audited as ``security.agent_refused``. Owner requests pass."""
    agent = _agent_header(request)
    if agent is None:
        return
    write_audit_log(
        db,
        "security.agent_refused",
        user_id=user.id,
        detail=f"Agent {agent} attempted to {what} — agents may never do that.",
    )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=f"Agents may never {what}. Only the owner can do that.",
    )


def _agent_permission(
    request: Request, db: SASession, user: User, permission: str, action: str
) -> str | None:
    """On an action surface, an agent context must hold ``permission``
    (403 + audit when revoked). Owner requests (no header) pass and
    return None; an agent request returns its agent name."""
    agent = _agent_header(request)
    if agent is None:
        return None
    if not has_permission(db, user.id, agent, permission):
        deny_audit(db, user.id, agent, permission, action)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Agent {agent} does not have the {permission!r} permission "
                f"for {action}. The owner can grant it in the Security panel."
            ),
        )
    return agent


def _workspace_browse_allowed(request: Request, db: SASession, user: User, agent: str) -> None:
    """Workspace navigate/search act AS the workspace's agent, so the
    TARGET agent's ``browse`` permission is enforced whoever asks —
    owner or agent context. An agent context may also only drive its
    OWN workspace, never another agent's. Refusals are 403 + audit."""
    header_agent = _agent_header(request)
    if header_agent is not None and header_agent != agent:
        write_audit_log(
            db,
            "security.agent_refused",
            user_id=user.id,
            detail=f"Agent {header_agent} attempted to use {agent}'s workspace.",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Agent {header_agent} cannot use {agent}'s workspace.",
        )
    if not has_permission(db, user.id, agent, "browse"):
        deny_audit(db, user.id, agent, "browse", f"navigate/search {agent}'s workspace")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Agent {agent} does not have the 'browse' permission. "
                "The owner can grant it in the Security panel."
            ),
        )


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
    # Security audit fix (Defect 1): a missing/invalid memory key or a
    # tampered ciphertext fails loudly (503, safe message — never the
    # content or the key), never as silent empty data.
    from security.memory_encryption import (
        MemoryEncryptionError,
        MemoryKeyMissingError,
    )

    if isinstance(exc, (MemoryKeyMissingError, MemoryEncryptionError)):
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


def _restore_all_users() -> None:
    """Startup restore (Master Plan 2 v3, Phase 5, supplement §4):
    repair what a restart interrupted, for every user — running rows
    become honest failures, parents are recomputed, open work is left
    open (see controller.service.restore_interrupted_tasks). Runs
    once at app startup. Best-effort by design: a restore failure
    must never stop the app from starting — it is printed, and the
    owner can re-run it via POST /api/v1/controller/restore."""
    try:
        from database.session import get_session_factory

        factory = get_session_factory()
        db = factory()
        try:
            user_ids = [row.id for row in db.query(User).all()]
            for user_id in user_ids:
                restore_interrupted_tasks(db, user_id)
        finally:
            db.close()
    except Exception as exc:  # never block startup on restore
        print(f"[startup restore] skipped: {exc}")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    # Phase 8 (plan §5): one workspace manager per app instance. It
    # starts no browser until first use (lazy), and its profiles live
    # under settings.workspace_dir — outside the repo, never committed.
    workspace_manager = WorkspaceManager(base_dir=settings.workspace_dir)
    # Phase 11 (plan §10): the voice service is stateless — settings
    # live in the preferences table and are read per request.
    # Phase 11 (plan §22, T-9): the STT model follows the live
    # resource profile at startup — tiny on low, small on standard
    # and high (Phase 12: "small" is the shipped default);
    # UNIQUE_AI_WHISPER_MODEL always wins. On this VM
    # the profile is standard, so the model is "small".
    _startup_profile = describe_profile()
    voice_service = VoiceService(
        stt=WhisperSTT(model_name=select_whisper_model(_startup_profile["profile"]))
    )
    # Phase 11 (plan §22, T-9): the in-process background-work gate,
    # seeded from the same live profile (low → OCR deferred, cap 1).
    background_throttle = BackgroundThrottle(_startup_profile["background"])
    # Phase 12 (plan §11): one integration service per app instance —
    # the registry, the last-test record per integration, and the
    # in-memory pending drafts for the two-step confirmation flow.
    integration_service = IntegrationService()
    # Phase 13 (plan §12): WebAuthn one-time challenges (5-minute
    # expiry, consumed on first use — replayed challenges fail).
    webauthn_challenges = ChallengeStore()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        init_db(settings)
        # Phase 5 (supplement §4): restore persisted task state after
        # a restart — before serving any request.
        _restore_all_users()
        try:
            yield
        finally:
            workspace_manager.shutdown()

    app = FastAPI(
        title="UNIQUE AI",
        description="UNIQUE AI backend — Master Plan 2 Phase 2 (cloud base)",
        version="0.9.0",
        lifespan=lifespan,
    )
    app.state.workspace_manager = workspace_manager
    app.state.integration_service = integration_service
    # Master Plan 2 v3, Phase 9 (supplement §2): one provider
    # registry per app instance — it holds the usage counters, so it
    # is shared, not rebuilt per request. Per-request per-person keys
    # are bound through its context-local resolver (see the /api/v1
    # providers routes), never by rebuilding the registry.
    app.state.provider_registry = ProviderRegistry(settings=settings)

    # Phase 13 (re-audit List 2, items 32/35): mount the camera
    # permission gate and the Side Browser file routers. Both are
    # deny-by-default and owner-only; mutations are Master
    # Lock-gated through _mutating_owner like every other mutation.
    # (The factories never import backend.main, so there is no
    # circular import.)
    from backend.side_browser_files import (
        create_side_browser_files_router as _create_side_browser_files_router,
    )
    from security.camera_gate import CameraPermissionStore as _CameraPermissionStore
    from security.camera_gate import (
        create_camera_gate_router as _create_camera_gate_router,
    )

    app.include_router(
        _create_camera_gate_router(
            _CameraPermissionStore(settings.workspace_dir),
            _current_owner,
            _mutating_owner,
        )
    )
    app.include_router(
        _create_side_browser_files_router(get_db, _current_owner, _mutating_owner)
    )

    # Phase 13 (re-audit List 2, item 74): mount the failed-task
    # notifications router. Standalone router (no backend.main import
    # inside it); auth mirrors _current_user, same get_db object.
    from task_engine.notify_api import router as _task_notifications_router

    app.include_router(_task_notifications_router)

    # Security audit fix (Defect 1): a missing/invalid memory key or a
    # tampered memory ciphertext fails loudly with 503 (safe message —
    # never memory content or key material), never as silent empty
    # data, wherever in the request it surfaces (routes that only
    # catch MemoryValidationError would otherwise return a bare 500).
    from security.memory_encryption import (
        MemoryEncryptionError as _MemoryEncryptionError,
    )
    from security.memory_encryption import (
        MemoryKeyMissingError as _MemoryKeyMissingError,
    )
    from security.memory_encryption import unwrap_memory_error as _unwrap_memory_error

    @app.exception_handler(_MemoryKeyMissingError)
    @app.exception_handler(_MemoryEncryptionError)
    async def _memory_encryption_error_handler(request, exc):
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": str(exc)},
        )

    # SQLAlchemy wraps bind-param failures (e.g. a missing memory key
    # on a direct ORM write) in StatementError — unwrap to the same
    # loud 503; anything else re-raises for the default 500 handling.
    from sqlalchemy.exc import StatementError as _StatementError

    @app.exception_handler(_StatementError)
    async def _statement_error_handler(request, exc):
        cause = _unwrap_memory_error(exc)
        if cause is not None:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"detail": str(cause)},
            )
        raise exc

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
                device_id=req.device_id,
                device_name=req.device_name,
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

    def _do_persona_switch(
        db: SASession, user: User, request: Request, name: str | None
    ) -> tuple[str, str]:
        """The ONE persona-switch implementation, shared by the Plan 1
        ``POST /api/personas/switch`` and the versioned
        ``POST /api/v1/personas/switch`` (MP2 Phase 4, v3 §3).

        Validates the name (400 for an unknown persona), writes exactly
        ONE preference row — ``active_persona`` — and audits the switch
        (``persona_switch`` event). Conversations, messages and agent
        tasks are never touched, so switching is lossless by design.
        Returns ``(previous, active)``. Callers enforce owner-only +
        Master Lock through their dependencies.
        """
        candidate = (name or "").strip().lower()
        if not is_valid_persona(candidate):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="persona must be 'unique' or 'unica'.",
            )
        previous = get_active_persona(db, user.id)
        active = set_active_persona(db, user.id, candidate)
        write_audit_log(
            db,
            event="persona_switch",
            user_id=user.id,
            detail=f"Active persona switched from {previous} to {active}.",
            ip_address=_client_ip(request),
        )
        return previous, active

    # --- Master Plan 2 v3, Phase 2 (cloud base): /api/v1/* ----------
    # The versioned server boundary. Server owns orchestration,
    # agents, accounts, shared memory, DB, sync, tasks, scheduling,
    # integrations and security; the client (Phase 3 web app/PWA)
    # keeps UI, personalities, agent selection, voice controls, local
    # settings, offline cache, local tasks and notifications. NO
    # secret key ever lives in the client — the client holds only its
    # own session token, and every v1 mutation below is owner-only.

    @app.get("/api/v1/status", response_model=ApiV1StatusResponse)
    def api_v1_status(
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        return ApiV1StatusResponse(
            api_version="1",
            app_version="0.9.0",
            database=describe_database(settings),
            schema_version=get_schema_version(db.get_bind()),
            cloud=free_tier_summary(settings),
            locked=is_locked(db, user.id),
        )

    @app.get("/api/v1/cloud/status")
    def api_v1_cloud_status(user: User = Depends(_current_user)):
        # Free-only, honest: each provider configured or
        # needs-credentials; no true 24/7 on the free tier.
        return free_tier_summary(settings)

    @app.get("/api/v1/cloud/wake")
    def api_v1_cloud_wake(
        url: str,
        user: User = Depends(_current_owner),
    ):
        # T-25: measure one wake of a free server. Owner-only; the URL
        # must be http(s), the wait is capped at the 120 s threshold,
        # and the call is a read-only GET that changes nothing.
        if not url.lower().startswith(("http://", "https://")):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="url must start with http:// or https://.",
            )
        result = measure_wake(url)
        result["sleep_behaviour"] = describe_sleep_behaviour()
        return result

    @app.get("/api/v1/performance/profile")
    def api_v1_performance_profile(user: User = Depends(_current_user)):
        # T-9: live resource profile — light mode, model selection,
        # background policy — from live host readings, never simulated
        # or hard-coded. Re-read on every call so a machine under
        # memory pressure is reported as it is now, not at startup.
        profile = describe_profile()
        profile["background_throttle"] = {
            "running": background_throttle.running(),
            "recent_decisions": background_throttle.decisions(limit=10),
        }
        return profile

    # --- Background jobs (T-29) --------------------------------------
    # Phase 12: the persistent background-jobs queue — the v3 home
    # for recurring tasks and the offline task queue (traceability
    # matrix P1-9b/P1-9c). Every run goes through the Phase 11
    # BackgroundThrottle gate (background_throttle, the startup
    # instance above); a deferral leaves the job queued with a
    # decision-log entry. Mutations are owner-only and refuse 423
    # under the Master Lock (via _mutating_owner), like every other
    # mutating endpoint. Reads are owner-only.
    from background_jobs.handlers import HANDLERS as _BG_HANDLERS
    from background_jobs.queue import (
        enqueue_job as _bg_enqueue,
    )
    from background_jobs.queue import (
        get_job as _bg_get,
    )
    from background_jobs.queue import (
        job_to_dict as _bg_to_dict,
    )
    from background_jobs.queue import (
        list_jobs as _bg_list,
    )
    from background_jobs.queue import (
        run_due_jobs as _bg_run_due,
    )
    from background_jobs.queue import (
        run_job as _bg_run,
    )

    def _bg_online() -> bool:
        # Best-effort live connectivity from the profile readings:
        # network_down means the device is offline. Any failure to
        # read the profile defaults to online (the queue itself, not
        # the probe, is the source of truth for what runs).
        try:
            return not describe_profile()["readings"]["network_down"]
        except Exception:
            return True

    def _bg_events(db, job_id: int) -> list:
        from database.models import BackgroundJobEvent

        return (
            db.query(BackgroundJobEvent)
            .filter(BackgroundJobEvent.job_id == job_id)
            .order_by(BackgroundJobEvent.id.asc())
            .all()
        )

    @app.post("/api/v1/background-jobs")
    def api_v1_background_jobs_create(
        body: dict,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        kind = (body or {}).get("kind")
        payload = (body or {}).get("payload") or {}
        interval = (body or {}).get("interval_seconds")
        requires_online = bool((body or {}).get("requires_online", False))
        if not kind or not isinstance(kind, str):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="kind must be a non-empty string")
        if not isinstance(payload, dict):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="payload must be an object")
        if interval is not None and (not isinstance(interval, int) or interval <= 0):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="interval_seconds must be a positive integer when set")
        try:
            job = _bg_enqueue(db, user.id, kind, payload,
                              interval_seconds=interval,
                              requires_online=requires_online)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return _bg_to_dict(job)

    @app.get("/api/v1/background-jobs")
    def api_v1_background_jobs_list(
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        rows, total = _bg_list(db, user.id, status=status, limit=limit, offset=offset)
        return {"jobs": [_bg_to_dict(r) for r in rows], "total": total,
                "limit": max(1, min(limit, 200)), "offset": max(0, offset)}

    @app.get("/api/v1/background-jobs/{job_id}")
    def api_v1_background_jobs_get(
        job_id: int,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        job = _bg_get(db, job_id, user_id=user.id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="job not found")
        return _bg_to_dict(job, events=_bg_events(db, job.id))

    @app.post("/api/v1/background-jobs/{job_id}/run")
    def api_v1_background_jobs_run(
        job_id: int,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        job = _bg_get(db, job_id, user_id=user.id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="job not found")
        outcome = _bg_run(db, job, background_throttle, _BG_HANDLERS,
                          online=_bg_online())
        return {"job": _bg_to_dict(job, events=_bg_events(db, job.id)),
                "decision": outcome.decision, "reason": outcome.reason,
                "result": outcome.result}

    @app.post("/api/v1/background-jobs/run-due")
    def api_v1_background_jobs_run_due(
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        outcomes = _bg_run_due(db, background_throttle, _BG_HANDLERS,
                               user_id=user.id, online=_bg_online())
        return {"ran": [
            {"job_id": o.job_id, "decision": o.decision, "reason": o.reason,
             "status": o.status, "result": o.result}
            for o in outcomes
        ]}

    # --- Sync (T-24/T-27) -------------------------------------------
    # Agent contexts are refused: sync is account-level state, and a
    # sync push must never let an agent overwrite the owner's data.

    @app.get("/api/v1/sync/changes")
    def api_v1_sync_changes(
        entity_type: str | None = None,
        limit: int = 100,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        return [change_to_dict(row) for row in list_history(db, user.id, entity_type, limit)]

    @app.post("/api/v1/sync/push", status_code=status.HTTP_201_CREATED)
    def api_v1_sync_push(
        req: SyncPushRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "push synced changes")
        if not req.entity_type.strip() or not req.entity_id.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="entity_type and entity_id must not be empty.",
            )
        try:
            row = push_change(
                db, user.id, req.entity_type.strip(), req.entity_id.strip(),
                req.operation.strip() or "update", req.payload,
                origin_device_id=req.origin_device_id,
            )
        except SyncConflict as exc:
            # Sensitive entity, conflicting write: 409, nothing applied.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        except SyncError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return change_to_dict(row)

    @app.post("/api/v1/sync/conflicts/{change_id}/resolve")
    def api_v1_sync_resolve(
        change_id: int,
        req: SyncConflictResolveRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "resolve a sync conflict")
        try:
            row = resolve_conflict(db, user.id, change_id, req.resolution.strip())
        except SyncError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return change_to_dict(row)

    @app.post("/api/v1/sync/restore/{change_id}", status_code=status.HTTP_201_CREATED)
    def api_v1_sync_restore(
        change_id: int,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "restore a synced version")
        try:
            row = restore_version(db, user.id, change_id)
        except SyncError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return change_to_dict(row)

    @app.get("/api/v1/sync/queue")
    def api_v1_sync_queue(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        from database.models import SyncQueue as SyncQueueModel

        rows = (
            db.query(SyncQueueModel)
            .filter(SyncQueueModel.user_id == user.id)
            .order_by(SyncQueueModel.id.desc())
            .limit(200)
            .all()
        )
        return [queue_to_dict(row) for row in rows]

    @app.post("/api/v1/sync/queue", status_code=status.HTTP_201_CREATED)
    def api_v1_sync_enqueue(
        req: SyncPushRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "queue offline work")
        if not req.entity_type.strip() or not req.entity_id.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="entity_type and entity_id must not be empty.",
            )
        try:
            row = enqueue_offline(
                db, user.id, req.entity_type.strip(), req.entity_id.strip(),
                req.operation.strip() or "update", req.payload,
                device_id=req.origin_device_id,
            )
        except SyncError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return queue_to_dict(row)

    @app.post("/api/v1/sync/queue/drain")
    def api_v1_sync_drain(
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "drain the offline queue")
        return drain_queue(db, user.id)

    # --- Per-device sessions (T-2) -----------------------------------

    @app.get("/api/v1/sessions")
    def api_v1_sessions(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        return list_sessions(db, user.id)

    @app.get("/api/v1/devices")
    def api_v1_devices(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        return list_devices(db, user.id)

    @app.delete("/api/v1/sessions/{session_id}")
    def api_v1_revoke_session(
        session_id: int,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "revoke a session")
        # Revoking the session that IS this request logs the caller
        # out too — that is the point of revoking it, and the response
        # still returns normally.
        return {"revoked": revoke_session(db, user.id, session_id)}

    @app.delete("/api/v1/devices/{device_id}")
    def api_v1_revoke_device(
        device_id: str,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "revoke a device")
        return {"device_id": device_id, "sessions_revoked": revoke_device(db, user.id, device_id)}

    # --- Account deletion (v3 §23, T-23) — backend only ------------
    # Two-step: request (re-authentication) → confirm (explicit final
    # approval + re-authentication again). The UI comes in Phase 3.

    @app.get("/api/v1/account/delete/status")
    def api_v1_delete_status(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        return {"pending": deletion_status(db, user.id)}

    @app.post("/api/v1/account/delete/request", status_code=status.HTTP_201_CREATED)
    def api_v1_delete_request(
        req: AccountDeleteRequestBody,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "request account deletion")
        if not req.password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Password is required to verify your identity.",
            )
        try:
            row = request_deletion(db, user, req.password, reason=req.reason)
        except AccountDeletionError as exc:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
        return {
            "id": row.id,
            "status": row.status,
            "requested_at": row.requested_at.isoformat() if row.requested_at else None,
        }

    @app.post("/api/v1/account/delete/confirm")
    def api_v1_delete_confirm(
        req: AccountDeleteConfirmBody,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "confirm account deletion")
        if not req.password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Password is required to verify your identity.",
            )
        try:
            summary = confirm_deletion(db, user, req.password, confirm=req.confirm)
        except AccountDeletionError as exc:
            status_code = (
                status.HTTP_401_UNAUTHORIZED
                if "incorrect" in str(exc)
                else status.HTTP_400_BAD_REQUEST
            )
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc
        return summary

    @app.post("/api/v1/account/delete/cancel")
    def api_v1_delete_cancel(
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "cancel account deletion")
        return {"cancelled": cancel_deletion(db, user)}

    # --- Master Plan 2 v3, Phase 9: integrations, security, privacy --
    # (v3 §16/§17/§23, supplement §2/§5; T-22/T-23/T-33/T-38.)
    #
    # The versioned surface for the Phase 3 dashboard. The unversioned
    # /api/integrations/* and /api/security/* routes stay as they are
    # (Plan 1, untouched) — v1 is the same behaviour through the new
    # boundary, PLUS the per-person key resolver: every v1
    # integration call runs with the owner's stored keys bound, so a
    # stored key is used before the environment fallback.

    def _v1_key_resolver(db: SASession, user_id: int):
        """(env_var) -> stored per-person key value, or None.

        Passed to ``integrations.base.bind_key_resolver`` around each
        v1 integration call, and to the provider registry around each
        provider call. The decrypted value never leaves this closure
        except into a provider client.
        """
        def resolve(env_var: str) -> str | None:
            return resolve_key_for_env(db, user_id, env_var)

        return resolve

    def _v1_provider_key_resolver(db: SASession, user_id: int):
        """(provider_name) -> stored per-person key value, or None."""
        def resolve(provider_name: str) -> str | None:
            return get_api_key_value(db, user_id, provider_name)

        return resolve

    # --- per-person encrypted API keys (v3 §16/§17) ------------------
    # Owner-only, agent contexts refused outright (agents must never
    # see, change, or use the owner's keys except through a provider
    # call the owner approved). Mutations refuse with 423 under the
    # Master Lock. Key VALUES are never returned — listings are
    # masked, and store/rotate return the masked row only.

    @app.get("/api/v1/api-keys")
    def api_v1_list_api_keys(
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "list API keys")
        stored = list_api_keys(db, user.id)
        stored_names = {k["provider"] for k in stored}
        return {
            "keys": stored,
            "providers": [
                {"name": name, "stored": name in stored_names}
                for name in ("whatsapp", "facebook", "instagram", "tiktok", "youtube", "gmail", "drive", "calendar", "gemini")
            ],
            "encryption": "AES-256-GCM (UNIQUE_AI_MEMORY_KEY); values are never returned, only masked.",
            "fallback": "Environment variables remain the legacy fallback for providers with no stored key.",
        }

    @app.post("/api/v1/api-keys", status_code=status.HTTP_201_CREATED)
    def api_v1_store_api_key(
        req: ApiKeyStoreRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "store an API key")
        try:
            name = validate_provider(req.provider)
        except ApiKeyError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if not (req.value or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide a 'value' (the API key to store, encrypted).",
            )
        try:
            stored = store_api_key(db, user.id, name, req.value, ip_address=_client_ip(request))
        except ApiKeyError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return stored

    @app.post("/api/v1/api-keys/{provider}/rotate")
    def api_v1_rotate_api_key(
        provider: str,
        req: ApiKeyStoreRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "rotate an API key")
        if not (req.value or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide a 'value' (the new API key).",
            )
        try:
            return rotate_api_key(db, user.id, provider, req.value, ip_address=_client_ip(request))
        except ApiKeyError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.delete("/api/v1/api-keys/{provider}")
    def api_v1_delete_api_key(
        provider: str,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "delete an API key")
        try:
            deleted = delete_api_key(db, user.id, provider, ip_address=_client_ip(request))
        except ApiKeyError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No API key is stored for provider {provider!r}.",
            )
        return {"deleted": provider.strip().lower()}

    # --- integrations, versioned (v3 §16; T-22/T-33) ------------------
    # Same behaviour as the unversioned /api/integrations/* routes,
    # with the per-person key resolver bound. Draft → Confirm →
    # Execute is unchanged: a draft executes NOTHING, and only an
    # explicit confirm (carrying the draft id) executes it. TikTok /
    # YouTube stay drafts-only for publishing where the official API,
    # account permission or platform terms do not allow direct
    # publishing — the integration clients refuse those workflows
    # with an honest reason, never a fake success.

    @app.get("/api/v1/integrations")
    def api_v1_list_integrations(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        with bind_integration_key_resolver(_v1_key_resolver(db, user.id)):
            integrations = integration_service.list_integrations()
        return {
            "integrations": integrations,
            "note": (
                "Statuses are honest: 'needs-credentials' until the owner stores a key "
                "or sets the environment variable; 'connected' only after a live test "
                "succeeds. No real credentials exist in this install — test actions run "
                "against the mock/local provider and are labelled needs-credentials for "
                "real connections; a real connection is never faked."
            ),
        }

    @app.get("/api/v1/integrations/{name}")
    def api_v1_get_integration(
        name: str,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        with bind_integration_key_resolver(_v1_key_resolver(db, user.id)):
            try:
                return integration_service.detail(name)
            except Exception as exc:
                raise _integration_error_to_http(exc) from exc

    @app.post("/api/v1/integrations/{name}/test")
    def api_v1_test_integration(
        name: str,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "test an integration")
        with bind_integration_key_resolver(_v1_key_resolver(db, user.id)):
            try:
                result = integration_service.test(name)
            except Exception as exc:
                raise _integration_error_to_http(exc) from exc
        write_audit_log(
            db,
            event="integration.test",
            user_id=user.id,
            detail=f"Integration {name}: live test {result['status']} (v1).",
            ip_address=_client_ip(request),
        )
        return result

    @app.post("/api/v1/integrations/{name}/read")
    def api_v1_read_integration(
        name: str,
        req: IntegrationReadRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_permission(request, db, user, "integrations", f"read from {name}")
        if not (req.action or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide an 'action' (a read-only workflow).",
            )
        with bind_integration_key_resolver(_v1_key_resolver(db, user.id)):
            try:
                result = integration_service.execute_read(name, req.action.strip(), req.params)
            except Exception as exc:
                raise _integration_error_to_http(exc) from exc
        write_audit_log(
            db,
            "integration.read",
            user_id=user.id,
            detail=f"Integration {name}: read workflow {req.action.strip()} executed (v1).",
            ip_address=_client_ip(request),
        )
        return result

    @app.post("/api/v1/integrations/{name}/draft")
    def api_v1_draft_integration(
        name: str,
        req: IntegrationDraftRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_permission(request, db, user, "integrations", f"draft for {name}")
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
        with bind_integration_key_resolver(_v1_key_resolver(db, user.id)):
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
            detail=f"Integration {name}: draft {draft.id} created for {draft.action} (v1; not sent — awaiting confirmation).",
            ip_address=_client_ip(request),
        )
        return {
            **draft.as_dict(),
            "requires_confirmation": True,
            "message": "Draft created — nothing was sent. Confirm it with POST /api/v1/integrations/"
            f"{name}/confirm carrying draft_id {draft.id!r} to execute it.",
        }

    @app.post("/api/v1/integrations/{name}/confirm")
    def api_v1_confirm_integration(
        name: str,
        req: IntegrationConfirmRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_permission(request, db, user, "integrations", f"confirm for {name}")
        if not (req.draft_id or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide a 'draft_id' from a draft created for this integration.",
            )
        with bind_integration_key_resolver(_v1_key_resolver(db, user.id)):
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
            detail=f"Integration {name}: draft {draft.id} confirmed and executed ({draft.action}) (v1).",
            ip_address=_client_ip(request),
        )
        return draft.as_dict()

    @app.get("/api/v1/integrations/{name}/drafts")
    def api_v1_list_integration_drafts(
        name: str,
        user: User = Depends(_current_owner),
    ):
        try:
            integration_service.get(name)
        except Exception as exc:
            raise _integration_error_to_http(exc) from exc
        return integration_service.list_drafts(user.id)

    # --- model providers, versioned (supplement §2; T-33) -------------
    # The registry view: every provider with its model, capabilities,
    # configured-ness and key source (per-person store / environment /
    # none) — never a key value. POST /chat answers through the
    # primary with fallback to available+authorised alternatives
    # only; the mock is never an implicit fallback.

    @app.get("/api/v1/providers")
    def api_v1_list_providers(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        registry = app.state.provider_registry
        with bind_provider_key_resolver(_v1_provider_key_resolver(db, user.id)):
            return {
                "providers": registry.describe(),
                "usage": registry.usage(),
                "note": (
                    "Usage counters are per app instance (they reset on restart). "
                    "A provider counts as configured only when a key is present — "
                    "per-person store first, environment second. The mock provider "
                    "is test-only and is never an implicit fallback."
                ),
            }

    @app.get("/api/v1/providers/usage")
    def api_v1_providers_usage(
        user: User = Depends(_current_owner),
    ):
        return {"usage": app.state.provider_registry.usage()}

    @app.get("/api/v1/providers/{name}")
    def api_v1_get_provider(
        name: str,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        registry = app.state.provider_registry
        if (name or "").strip().lower() not in registry.names():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Unknown AI provider {name!r}. Available: " + ", ".join(registry.names()) + ".",
            )
        with bind_provider_key_resolver(_v1_provider_key_resolver(db, user.id)):
            return registry.config_for(name).__dict__ | {
                "configured": registry.build(name).is_configured(),
            }

    @app.post("/api/v1/providers/chat")
    def api_v1_providers_chat(
        req: ProviderChatRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        if not (req.message or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide a 'message' to send to the provider.",
            )
        registry = app.state.provider_registry
        messages = [ProviderChatMessage(role="user", content=req.message.strip())]
        with bind_provider_key_resolver(_v1_provider_key_resolver(db, user.id)):
            try:
                response = registry.chat_with_fallback(
                    messages,
                    primary=req.provider or None,
                    fallbacks=req.fallbacks or None,
                )
            except ProviderError as exc:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
                ) from exc
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
                ) from exc
        write_audit_log(
            db,
            "provider.chat",
            user_id=user.id,
            detail=f"Provider chat answered by {response.provider} ({response.model}).",
            ip_address=_client_ip(request),
        )
        return {
            "provider": response.provider,
            "model": response.model,
            "text": response.text,
            "usage": response.usage,
        }

    # --- tool registry, versioned (supplement §5) ----------------------
    # The formal registry endpoint: every tool with its name, purpose,
    # input/output schema, permission requirement, timeout and test
    # case. Enforcement lives on the call path
    # (POST /api/v1/controller/tools/{tool}/call) — an unauthorised
    # agent call is blocked with 403 + an audit row there.

    @app.get("/api/v1/tools")
    def api_v1_tools(user: User = Depends(_current_owner)):
        return {
            "tools": [entry.as_dict() for entry in list_tool_entries()],
            "enforcement": (
                "Calls go through POST /api/v1/controller/tools/{tool}/call: "
                "the calling agent must hold the tool's permission, "
                "'run_code' is owner-only, and every call, denial, failure "
                "and timeout is written to the audit log."
            ),
        }

    # --- security status, versioned (v3 §17) ---------------------------
    # The v1 status gathers what the dashboard's Security drawer needs
    # in one call: Master Lock state, Emergency Stop availability,
    # live sessions, the audit summary, per-agent permissions and the
    # honest biometric state (platform authenticator: "not-checked" —
    # only the browser can probe it; the server never guesses).

    @app.get("/api/v1/security/status")
    def api_v1_security_status(
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "read the security status")
        state = lock_state(db, user.id)
        sessions = list_sessions(db, user.id)
        active_sessions = [s for s in sessions if s.get("active")]
        audit_total = db.query(AuditLog).filter(AuditLog.user_id == user.id).count()
        recent = (
            db.query(AuditLog)
            .filter(AuditLog.user_id == user.id)
            .order_by(AuditLog.id.desc())
            .limit(5)
            .all()
        )
        enrolled = (
            db.query(WebAuthnCredential)
            .filter(WebAuthnCredential.user_id == user.id)
            .count()
        )
        # Backup status (survey §3 — there is no backup status helper
        # in security/backup.py, so the last backup is read from the
        # audit trail, which records every backup download for real).
        last_backup = (
            db.query(AuditLog)
            .filter(
                AuditLog.user_id == user.id,
                AuditLog.event.in_(["security.backup_created", "memory.backup"]),
            )
            .order_by(AuditLog.id.desc())
            .first()
        )
        return {
            **state,
            "emergency_stop_available": True,
            "agents": 7,
            "backup": {
                "last_backup_at": _iso(last_backup.created_at) if last_backup else None,
                "last_backup_event": last_backup.event if last_backup else None,
            },
            "sessions": {
                "total": len(sessions),
                "active": len(active_sessions),
                "devices": len({s.get("device_id") for s in sessions}),
            },
            "audit": {
                "total": audit_total,
                "recent": [
                    {"event": row.event, "detail": row.detail or "", "created_at": _iso(row.created_at)}
                    for row in recent
                ],
            },
            "agent_permissions": get_permissions(db, user.id),
            "biometrics": {
                "enrolled_count": enrolled,
                "platform_authenticator": "not-checked",
                "note": (
                    "Whether this device has a platform authenticator (fingerprint / "
                    "face / PIN) can only be probed in the browser. No biometric data "
                    "ever reaches this server."
                ),
            },
        }

    @app.get("/api/v1/security/audit")
    def api_v1_security_audit(
        request: Request,
        event: str | None = None,
        limit: int = 50,
        offset: int = 0,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "read the audit trail")
        limit = max(1, min(limit, 200))
        offset = max(0, offset)
        query = db.query(AuditLog).filter(AuditLog.user_id == user.id)
        if event:
            query = query.filter(AuditLog.event == event.strip())
        total = query.count()
        rows = query.order_by(AuditLog.id.desc()).offset(offset).limit(limit).all()
        return {
            "events": [
                {
                    "id": row.id,
                    "event": row.event,
                    "detail": row.detail or "",
                    "user_id": row.user_id,
                    "ip_address": row.ip_address,
                    "created_at": _iso(row.created_at),
                }
                for row in rows
            ],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @app.delete("/api/v1/security/sessions/{session_id}")
    def api_v1_security_revoke_session(
        session_id: int,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # Alias of DELETE /api/v1/sessions/{id} on the security
        # surface, so the Security drawer revokes from one place.
        _reject_agent_context(request, db, user, "revoke a session")
        return {"revoked": revoke_session(db, user.id, session_id)}

    # --- privacy export + deletion verification (v3 §23; T-23) ---------
    # GET /api/v1/privacy/export returns ALL of the user's personal
    # data in one readable document (JSON + a human-readable summary
    # on top). Stored API keys appear only as masked inventory —
    # never a key value. The deletion flow itself stays on the
    # existing /api/v1/account/delete/* endpoints (request with
    # re-authentication → confirm with explicit final approval +
    # re-authentication); GET /api/v1/privacy/deletion/scan is the
    # post-deletion verification T-23 requires.

    @app.get("/api/v1/privacy/export")
    def api_v1_privacy_export(
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "export personal data")
        return export_all_user_data(
            db,
            user.id,
            drafts=integration_service.list_drafts(user.id),
            ip_address=_client_ip(request),
        )

    @app.get("/api/v1/privacy/deletion/scan")
    def api_v1_privacy_deletion_scan(
        request: Request,
        request_id: int | None = None,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "scan after account deletion")
        try:
            return verify_deletion(db, request_id=request_id)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @app.get("/api/v1/privacy/retention")
    def api_v1_privacy_retention(user: User = Depends(_current_owner)):
        return {"retention_statement": RETENTION_STATEMENT}

    # --- Platforms, versioned (MP2 Phase 10, v3 §19, T-1/T-26/T-37) --
    # The corrected §19 platform order (amendments §A, Chromebook
    # FIRST) is the single source of truth: platforms/matrix.py.
    # Read-only surface — any signed-in user may read it; nothing
    # here mutates anything, so no owner-only gate and no Master Lock
    # gate. Every size carries its own status (measured / documented /
    # untested / not-applicable) — an untested platform is labelled
    # UNTESTED, never passed (T-1's own method). Windows 7 is
    # EXCLUDED, not unknown: GET /api/v1/platforms/windows-7 answers
    # with status "excluded" instead of 404.

    @app.get("/api/v1/platforms")
    def api_v1_list_platforms(user: User = Depends(_current_user)):
        return {
            "platforms": PLATFORMS,
            "order": platform_order(),
            "note": (
                "Corrected §19 order (amendments §A): Chromebook PWA "
                "first. Windows 7 is excluded. 'verified' is the honest "
                "test state for this install — a platform marked "
                "'untested-on-device' was never launched on real "
                "hardware here and must not be called passed."
            ),
        }

    @app.get("/api/v1/platforms/detect")
    def api_v1_detect_platform(
        request: Request,
        electron_platform: str | None = None,
        electron_version: str | None = None,
        user: User = Depends(_current_user),
    ):
        # NOTE: this route must stay ABOVE /api/v1/platforms/{id} —
        # FastAPI matches "/detect" against "{id}" otherwise.
        result = detect_platform(
            request.headers.get("user-agent"),
            electron_platform=electron_platform,
            electron_version=electron_version,
        )
        return result

    @app.get("/api/v1/platforms/electron")
    def api_v1_electron_record(user: User = Depends(_current_user)):
        installed = installed_electron_version()
        record = dict(ELECTRON_RECORD)
        record["installed_version"] = installed
        record["installed_matches_record"] = installed == ELECTRON_RECORD["version"]
        return record

    @app.get("/api/v1/platforms/{platform_id}")
    def api_v1_get_platform(
        platform_id: str, user: User = Depends(_current_user)
    ):
        entry = get_platform(platform_id)
        if entry is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Unknown platform: {platform_id!r}",
            )
        return entry

    @app.get("/api/v1/platforms/{platform_id}/sizes")
    def api_v1_platform_sizes(
        platform_id: str, user: User = Depends(_current_user)
    ):
        if get_platform(platform_id) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Unknown platform: {platform_id!r}",
            )
        return {
            "platform_id": platform_id,
            "sizes": measure_sizes()[platform_id],
            "note": (
                "T-26 five numbers: download package, installed base "
                "app, optional voice models, full offline models, "
                "post-update storage. Each carries measured / "
                "documented / untested / not-applicable — an untested "
                "number is stated as untested, never invented. The "
                "<1 GB base-install target is a target, not a "
                "guarantee (amendments §C V3-4)."
            ),
        }

    @app.get("/api/v1/platforms/{platform_id}/install")
    def api_v1_platform_install(
        platform_id: str, user: User = Depends(_current_user)
    ):
        entry = get_platform(platform_id)
        if entry is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Unknown platform: {platform_id!r}",
            )
        return {
            "platform_id": platform_id,
            "name": entry["name"],
            "status": entry["status"],
            "route": entry["route"],
            "electron_required": entry["electron_required"],
            "browser_floor": entry["browser_floor"],
            "install_steps": entry["install_steps"],
            "verified": entry["verified"],
            "verification_note": entry["verification_note"],
        }

    # --- Personas, versioned (MP2 Phase 4, v3 §3, T-3/T-4) ------------
    # The same persona surface as the Plan 1 ``/api/personas`` routes
    # below, on the versioned ``/api/v1`` boundary the Phase 3
    # dashboard uses. Same response shapes, same single source of
    # truth: the v1 switch writes the same ``active_persona``
    # preference row (see ``_do_persona_switch``) — there is no second
    # store, so the old endpoints and v1 can never disagree about
    # which persona is active. ``is_active`` is the CURRENT default
    # (the user's last preference); ``is_default`` marks the FIRST-RUN
    # default (UNICA), which applies only before any preference
    # exists. First run with no preference: UNICA answers.

    @app.get("/api/v1/personas", response_model=list[PersonaResponse])
    def api_v1_list_personas(
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        active = get_active_persona(db, user.id)
        return [_persona_response(p.name, active) for p in list_personas()]

    @app.get("/api/v1/personas/current", response_model=PersonaResponse)
    def api_v1_current_persona(
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        active = get_active_persona(db, user.id)
        return _persona_response(active, active)

    @app.post("/api/v1/personas/switch", response_model=SwitchPersonaResponse)
    def api_v1_switch_persona(
        req: SwitchPersonaRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # Only the owner may switch — never an agent context, never
        # while the Master Lock is on (423 via _mutating_owner).
        _reject_agent_context(request, db, user, "switch the active persona")
        if not user.is_owner:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the owner may switch the active persona.",
            )
        previous, active = _do_persona_switch(db, user, request, req.persona)
        return SwitchPersonaResponse(
            active_persona=active,
            display_name=get_persona(active).display_name,
            previous_persona=previous,
        )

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
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # Only the owner may switch the active persona — never an agent
        # context, never while the Master Lock is on.
        _reject_agent_context(request, db, user, "switch the active persona")
        if not user.is_owner:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the owner may switch the active persona.",
            )
        # One implementation, shared with POST /api/v1/personas/switch
        # (MP2 Phase 4): same preference row, same audit event.
        previous, active = _do_persona_switch(db, user, request, req.persona)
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
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # An agent context needs the "files" permission to write memory.
        _agent_permission(request, db, user, "files", "create a memory")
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
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_permission(request, db, user, "files", "edit a memory")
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
        request: Request,
        confirm: bool = False,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # Phase 13 (plan §12): deleting a memory is destructive — it
        # needs an explicit confirmation (?confirm=true). Without it
        # the call is refused and nothing is deleted.
        _agent_permission(request, db, user, "files", "delete a memory")
        if confirm is not True:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Deleting a memory requires explicit confirmation: pass ?confirm=true.",
            )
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

    @app.delete("/api/memory/conversations/{conversation_id}")
    def delete_conversation_route(
        conversation_id: int,
        request: Request,
        confirm: bool = False,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # Phase 13 (plan §12): deleting a conversation (and all of its
        # messages) is destructive — explicit confirmation required.
        _agent_permission(request, db, user, "files", "delete a conversation")
        if confirm is not True:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Deleting a conversation requires explicit confirmation: pass ?confirm=true.",
            )
        try:
            _memory_service(user, db).delete_conversation(conversation_id)
        except MemoryNotFound as exc:
            raise _memory_error_to_http(exc) from exc
        return {"deleted": conversation_id}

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
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # Settings changes are owner-only and audited (Phase 13).
        _reject_agent_context(request, db, user, "change settings")
        try:
            row = _memory_service(user, db).set_preference(key, req.value)
        except MemoryValidationError as exc:
            raise _memory_error_to_http(exc) from exc
        write_audit_log(
            db,
            "settings.preference_changed",
            user_id=user.id,
            detail=f"Preference {key!r} changed.",
            ip_address=_client_ip(request),
        )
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
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_permission(request, db, user, "files", "add a project note")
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
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        # Phase 13: a backup creation is a sensitive action — audited.
        # (Reading a backup is allowed while locked: the owner may need
        # it precisely when the app is stopped.)
        _reject_agent_context(request, db, user, "download a memory backup")
        envelope = make_backup(db, user.id)
        write_audit_log(
            db,
            "memory.backup",
            user_id=user.id,
            detail=(
                "Memory backup created "
                f"(encrypted={envelope.get('encrypted')})."
            ),
            ip_address=_client_ip(request),
        )
        return envelope

    @app.post("/api/memory/import", response_model=ImportResponse)
    def import_memory_route(
        req: ImportRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "import memory")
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
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "reassign an agent task")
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
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(name)
        if req.persona is not None and not is_valid_persona(req.persona.strip().lower()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="persona must be 'unique' or 'unica'.",
            )
        # Phase 13: an agent context needs the permission for the task's
        # capability (and the service enforces the same for the owner
        # path, plus the Master Lock).
        capability = (
            (req.capability or "").strip().lower()
            or get_agent_definition(name).specialty_capability
        )
        try:
            permission = permission_for_capability(capability)
        except PermissionValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        _agent_permission(
            request, db, user, permission, f"run a {capability} task as {name}"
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
        except AgentPermissionDenied as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
            ) from exc
        except AgentLocked as exc:
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED, detail=str(exc)
            ) from exc
        except AgentNotRunnable as exc:
            # Phase 5 (v3 §5, supplement §4): a paused/stopped agent
            # takes no new work.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc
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
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        if req.persona is not None and not is_valid_persona(req.persona.strip().lower()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="persona must be 'unique' or 'unica'.",
            )
        # Phase 13: an agent context distributing work needs the
        # "tasks" permission; the engine enforces per-subtask
        # permissions itself (and the Master Lock).
        _agent_permission(request, db, user, "tasks", "distribute a task")
        engine = TaskEngine(db, user.id, settings=settings)
        try:
            row = engine.distribute(
                req.request,
                persona=(req.persona or "unica").strip().lower(),
                is_owner=True,
            )
        except EngineLockedError as exc:
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED, detail=str(exc)
            ) from exc
        except EngineValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        except TaskEngineError as exc:
            # Phase 5 (v3 §5, supplement §4): no agent is available —
            # every agent is paused/stopped, or none holds the needed
            # permission. A conflict, not a server error.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc)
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
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(agent)
        # Phase 13: browsing needs the agent's "browse" permission —
        # navigating IS the agent browsing, whoever asked. Audited.
        _workspace_browse_allowed(request, db, user, agent)
        try:
            state = workspace_manager.navigate(agent, req.url)
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db,
            "workspace.navigate",
            user_id=user.id,
            detail=f"Workspace {agent}: navigated to {req.url}.",
            ip_address=_client_ip(request),
        )
        return _workspace_response(state)

    @app.post("/api/workspaces/{agent}/search", response_model=WorkspaceSearchResponse)
    def search_workspace_route(
        agent: str,
        req: WorkspaceSearchRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(agent)
        _workspace_browse_allowed(request, db, user, agent)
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
        except AgentPermissionDenied as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
            ) from exc
        except AgentLocked as exc:
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED, detail=str(exc)
            ) from exc
        except AgentNotRunnable as exc:
            # Phase 5 (v3 §5, supplement §4): a paused/stopped agent's
            # workspace takes no new work.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        except AgentValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        write_audit_log(
            db,
            "workspace.search",
            user_id=user.id,
            detail=f"Workspace {agent}: searched for {req.query.strip()!r}.",
            ip_address=_client_ip(request),
        )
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
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(agent)
        _agent_permission(request, db, user, "browse", f"close {agent}'s workspace")
        try:
            state = workspace_manager.close(agent)
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db,
            "workspace.close",
            user_id=user.id,
            detail=f"Workspace {agent} closed.",
            ip_address=_client_ip(request),
        )
        return _workspace_response(state)

    @app.post("/api/workspaces/close-all")
    def close_all_workspaces_route(
        req: ConfirmActionRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # Phase 13 (plan §12): closing ALL workspaces at once is a
        # destructive action — it needs an explicit confirmation. (No
        # route conflict with /{agent}/close: this path has three
        # segments, that one has four.)
        _reject_agent_context(request, db, user, "close all workspaces")
        if req.confirm is not True:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Closing all workspaces requires explicit confirmation: pass confirm=true.",
            )
        open_before = [
            state["agent"]
            for state in workspace_manager.list_workspaces()
            if state.get("status") != "closed"
        ]
        workspace_manager.close_all()
        write_audit_log(
            db,
            "workspace.close_all",
            user_id=user.id,
            detail=(
                "All workspaces closed"
                + (f" ({len(open_before)} were open)." if open_before else " (none were open).")
            ),
            ip_address=_client_ip(request),
        )
        return {"closed": open_before, "count": len(open_before)}

    # --- Master Plan 2 v3, Phase 6: versioned workspace surface ------
    # Mirrors the old /api/workspaces/* patterns exactly (same owner
    # reads, same _mutating_owner mutations, same _workspace_browse_
    # allowed cross-agent 403, same _reject_agent_context where the
    # old routes use it, same _workspace_response /
    # _workspace_error_to_http mapping, same audit style). The old
    # routes above are UNTOUCHED. Unknown agent → 404, bad input →
    # 400, no token → 401, non-owner → 403, browser failure → 502.

    @app.get("/api/v1/workspaces", response_model=list[WorkspaceResponse])
    def list_v1_workspaces_route(user: User = Depends(_current_owner)):
        return [
            _workspace_response(state)
            for state in workspace_manager.list_workspaces()
        ]

    @app.get(
        "/api/v1/agents/{agent}/workspace",
        response_model=WorkspaceResponse,
    )
    def get_v1_workspace_route(
        agent: str,
        user: User = Depends(_current_owner),
    ):
        _agent_or_404(agent)
        return _workspace_response(workspace_manager.status(agent))

    @app.post(
        "/api/v1/agents/{agent}/workspace/navigate",
        response_model=WorkspaceResponse,
    )
    def navigate_v1_workspace_route(
        agent: str,
        req: WorkspaceNavigateRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(agent)
        _workspace_browse_allowed(request, db, user, agent)
        try:
            state = workspace_manager.navigate(agent, req.url)
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db,
            "workspace.v1.navigate",
            user_id=user.id,
            detail=f"Workspace {agent}: navigated to {req.url}.",
            ip_address=_client_ip(request),
        )
        return _workspace_response(state)

    @app.post(
        "/api/v1/agents/{agent}/workspace/search",
        response_model=WorkspaceSearchResponse,
    )
    def search_v1_workspace_route(
        agent: str,
        req: WorkspaceSearchRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(agent)
        _workspace_browse_allowed(request, db, user, agent)
        if req.engine is not None and req.engine.strip().lower() not in (
            "duckduckgo",
            "bing",
            "wikipedia",
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="engine must be 'duckduckgo', 'bing' or 'wikipedia'.",
            )
        # Exactly like the old search route: the search runs through
        # the agent's OWN real workspace and the real result
        # titles/URLs are stored on the agent task row.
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
        except AgentPermissionDenied as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
            ) from exc
        except AgentLocked as exc:
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED, detail=str(exc)
            ) from exc
        except AgentNotRunnable as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        except AgentValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        write_audit_log(
            db,
            "workspace.v1.search",
            user_id=user.id,
            detail=f"Workspace {agent}: searched for {req.query.strip()!r}.",
            ip_address=_client_ip(request),
        )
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

    @app.post(
        "/api/v1/agents/{agent}/workspace/read",
        response_model=WorkspaceReadResponse,
    )
    def read_v1_workspace_route(
        agent: str,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(agent)
        _workspace_browse_allowed(request, db, user, agent)
        try:
            outcome = workspace_manager.read_page(agent)
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db,
            "workspace.v1.read",
            user_id=user.id,
            detail=f"Workspace {agent}: read page {outcome['url']}.",
            ip_address=_client_ip(request),
        )
        return WorkspaceReadResponse(**outcome)

    @app.post(
        "/api/v1/agents/{agent}/workspace/fill",
        response_model=WorkspaceFillResponse,
    )
    def fill_v1_workspace_route(
        agent: str,
        req: WorkspaceFillRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(agent)
        _workspace_browse_allowed(request, db, user, agent)
        if not req.fields:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="fields must be a non-empty list of {selector, value}.",
            )
        # A form submit is a sensitive action (v3 §6): it needs the
        # owner's explicit confirmation, passed here as confirm=true.
        if req.submit_selector and req.confirm is not True:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Submitting a form requires explicit confirmation: pass confirm=true.",
            )
        try:
            outcome = workspace_manager.fill_form(
                agent,
                [
                    {"selector": field.selector, "value": field.value}
                    for field in req.fields
                ],
                submit_selector=req.submit_selector,
                confirm=req.confirm,
            )
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db,
            "workspace.v1.fill",
            user_id=user.id,
            detail=(
                f"Workspace {agent}: filled {outcome['filled']} field(s)"
                + (" and submitted the form." if outcome["submitted"] else ".")
            ),
            ip_address=_client_ip(request),
        )
        return WorkspaceFillResponse(**outcome)

    @app.post(
        "/api/v1/agents/{agent}/workspace/download",
        response_model=WorkspaceDownloadResponse,
    )
    def download_v1_workspace_route(
        agent: str,
        req: WorkspaceDownloadRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(agent)
        _workspace_browse_allowed(request, db, user, agent)
        try:
            outcome = workspace_manager.download_file(
                agent, req.url, filename=req.filename
            )
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db,
            "workspace.v1.download",
            user_id=user.id,
            detail=(
                f"Workspace {agent}: downloaded {outcome['name']} "
                f"({outcome['size_bytes']} bytes) from {req.url}."
            ),
            ip_address=_client_ip(request),
        )
        return WorkspaceDownloadResponse(
            agent=agent.upper(),
            url=req.url,
            name=outcome["name"],
            filename=outcome["filename"],
            size_bytes=outcome["size_bytes"],
        )

    @app.post(
        "/api/v1/agents/{agent}/workspace/upload",
        response_model=WorkspaceUploadResponse,
    )
    async def upload_v1_workspace_route(
        agent: str,
        request: Request,
        file: UploadFile = File(...),
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(agent)
        _workspace_browse_allowed(request, db, user, agent)
        # Sanitised filename only — no path traversal, no absolute
        # paths; a bad name is a 400, never a write outside the
        # agent's own uploads directory.
        try:
            name = _safe_filename(file.filename)
        except WorkspaceValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        # 10 MB cap, enforced while reading (chunked, so an oversize
        # upload is refused before its bytes are all in memory).
        data = bytearray()
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > 10 * 1024 * 1024:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Upload is too large: maximum 10 MB.",
                )
        uploads_dir = workspace_manager.base_dir / agent.upper() / "uploads"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        (uploads_dir / name).write_bytes(bytes(data))
        try:
            recorded = workspace_manager.register_upload(agent, name)
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db,
            "workspace.v1.upload",
            user_id=user.id,
            detail=(
                f"Workspace {agent}: uploaded {name} "
                f"({recorded['size_bytes']} bytes)."
            ),
            ip_address=_client_ip(request),
        )
        return WorkspaceUploadResponse(
            agent=agent.upper(),
            filename=name,
            size_bytes=recorded["size_bytes"],
        )

    @app.post(
        "/api/v1/agents/{agent}/workspace/attach",
        response_model=WorkspaceAttachResponse,
    )
    def attach_v1_workspace_route(
        agent: str,
        req: WorkspaceAttachRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(agent)
        _workspace_browse_allowed(request, db, user, agent)
        try:
            outcome = workspace_manager.attach_file(
                agent, req.selector, req.filename
            )
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db,
            "workspace.v1.attach",
            user_id=user.id,
            detail=(
                f"Workspace {agent}: attached {req.filename} to "
                f"{req.selector}."
            ),
            ip_address=_client_ip(request),
        )
        return WorkspaceAttachResponse(**outcome)

    @app.post(
        "/api/v1/agents/{agent}/workspace/workflow",
        response_model=WorkspaceWorkflowResponse,
    )
    def workflow_v1_workspace_route(
        agent: str,
        req: WorkspaceWorkflowRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(agent)
        _workspace_browse_allowed(request, db, user, agent)
        steps = [
            {
                "action": step.action,
                "url": step.url,
                "query": step.query,
                "engine": step.engine,
                "fields": [
                    {"selector": field.selector, "value": field.value}
                    for field in step.fields
                ],
                "submit_selector": step.submit_selector,
                "confirm": step.confirm,
            }
            for step in req.steps
        ]
        try:
            outcome = workspace_manager.run_workflow(agent, steps)
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db,
            "workspace.v1.workflow",
            user_id=user.id,
            detail=(
                f"Workspace {agent}: workflow {outcome['status']} "
                f"({outcome['completed']}/{len(steps)} steps)."
            ),
            ip_address=_client_ip(request),
        )
        return WorkspaceWorkflowResponse(**outcome)

    @app.post(
        "/api/v1/agents/{agent}/workspace/share",
        response_model=WorkspaceShareResponse,
    )
    def share_v1_workspace_route(
        agent: str,
        req: WorkspaceShareRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(agent)
        _agent_or_404(req.to_agent)
        _workspace_browse_allowed(request, db, user, agent)
        try:
            outcome = workspace_manager.share_results(
                agent, req.to_agent, note=req.note
            )
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db,
            "workspace.v1.share",
            user_id=user.id,
            detail=(
                f"Workspace {agent} shared results with "
                f"{req.to_agent.upper()}."
            ),
            ip_address=_client_ip(request),
        )
        return WorkspaceShareResponse(
            agent=outcome["agent"],
            from_agent=outcome["from_agent"],
            note=outcome["note"],
            shared_results_count=outcome["shared_results_count"],
        )

    @app.get("/api/v1/agents/{agent}/workspace/screenshot")
    def screenshot_v1_workspace_route(
        agent: str,
        user: User = Depends(_current_owner),
    ):
        _agent_or_404(agent)
        try:
            png = workspace_manager.screenshot(agent)
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        return Response(content=png, media_type="image/png")

    @app.post(
        "/api/v1/agents/{agent}/workspace/close",
        response_model=WorkspaceResponse,
    )
    def close_v1_workspace_route(
        agent: str,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(agent)
        _agent_permission(request, db, user, "browse", f"close {agent}'s workspace")
        try:
            state = workspace_manager.close(agent)
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db,
            "workspace.v1.close",
            user_id=user.id,
            detail=f"Workspace {agent} closed.",
            ip_address=_client_ip(request),
        )
        return _workspace_response(state)

    @app.post("/api/v1/workspaces/close-all")
    def close_all_v1_workspaces_route(
        req: ConfirmActionRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # Like the old close-all route: closing ALL workspaces at once
        # is destructive and needs an explicit confirmation; agents
        # may never do it.
        _reject_agent_context(request, db, user, "close all workspaces")
        if req.confirm is not True:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Closing all workspaces requires explicit confirmation: pass confirm=true.",
            )
        open_before = [
            state["agent"]
            for state in workspace_manager.list_workspaces()
            if state.get("status") != "closed"
        ]
        workspace_manager.close_all()
        write_audit_log(
            db,
            "workspace.v1.close_all",
            user_id=user.id,
            detail=(
                "All workspaces closed"
                + (f" ({len(open_before)} were open)." if open_before else " (none were open).")
            ),
            ip_address=_client_ip(request),
        )
        return {"closed": open_before, "count": len(open_before)}

    # --- Master Plan 2 v3, Phase 8: four studios + Study Studio + map
    # + Side Browser (v3 §11/§12/§13/§14, T-17/T-18/T-19/T-35) --------
    # All routes are owner-only (reads _current_owner, mutations
    # _mutating_owner → 423 under the Master Lock). Studio files live
    # on disk per user (studios/common.py) — NO new DB table. Live
    # sources (Quran, hadith, geocoder, Wikipedia) are fetched for
    # real; an unreachable source is a 502, never a fake answer.
    # The open_studio voice command is flipped live in the WS handler
    # above (voice.commands.open_studio_event).

    def _studio_error_to_http(exc: Exception) -> HTTPException:
        if isinstance(exc, StudioNotFound):
            return HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
            )
        if isinstance(exc, StudioUnavailable):
            return HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            )
        if isinstance(exc, StudioError):
            return HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            )
        if isinstance(exc, (ValueError,)):
            return HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            )
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        )

    @app.get("/api/v1/studios")
    def list_v1_studios_route(user: User = Depends(_current_owner)):
        return {
            "studios": [
                {
                    "id": "document",
                    "name": "Document Studio",
                    "available": True,
                    "note": "CV (16 templates) + assignment (6 templates) documents, stored as real files.",
                },
                {
                    "id": "media",
                    "name": "Media Studio",
                    "available": True,
                    "note": "Media upload + ffprobe metadata + ffmpeg thumbnail/resize where the tools exist.",
                    "capabilities": studio_media.capabilities(),
                },
                {
                    "id": "islamic",
                    "name": "Islamic Studio",
                    "available": True,
                    "note": "Quran + hadith with authentic citations from the live sources; unverified claims are flagged.",
                },
                {
                    "id": "game",
                    "name": "Game Studio",
                    "available": True,
                    "note": "Game idea → project → a real standalone playable HTML game + ZIP.",
                },
            ],
            "study": {
                "id": "study",
                "name": "Study Studio",
                "available": True,
                "note": "Class + subject study, revision plans, practice from source text only, exam tracking, PCTB library. No-lie rule: answers come only from verified source text.",
            },
        }

    # -- Document Studio ----------------------------------------------
    @app.get("/api/v1/studios/document/templates")
    def document_templates_route(user: User = Depends(_current_owner)):
        return {
            "templates": studio_documents.TEMPLATES,
            "cv_count": len(studio_documents.CV_TEMPLATES),
            "assignment_count": len(studio_documents.ASG_TEMPLATES),
        }

    @app.post("/api/v1/studios/document", status_code=201)
    def document_create_route(
        req: DocumentCreateRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            doc = studio_documents.create_document(
                settings,
                user.id,
                kind=req.kind,
                title=req.title,
                template_id=req.template_id,
                fields=req.fields,
                chapters=req.chapters,
                study_context=req.study_context,
                source=req.source,
            )
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc
        write_audit_log(
            db, "studio.document.create", user_id=user.id,
            detail=f"Document Studio: created {req.kind} '{req.title}'.",
            ip_address=_client_ip(request),
        )
        return doc

    @app.get("/api/v1/studios/document")
    def document_list_route(user: User = Depends(_current_owner)):
        return {"documents": studio_documents.list_documents(settings, user.id)}

    @app.get("/api/v1/studios/document/{doc_id}")
    def document_get_route(doc_id: str, user: User = Depends(_current_owner)):
        try:
            return studio_documents.get_document(settings, user.id, doc_id)
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc

    @app.patch("/api/v1/studios/document/{doc_id}")
    def document_update_route(
        doc_id: str,
        req: DocumentUpdateRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            doc = studio_documents.update_document(
                settings, user.id, doc_id,
                title=req.title, fields=req.fields, chapters=req.chapters,
            )
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc
        write_audit_log(
            db, "studio.document.update", user_id=user.id,
            detail=f"Document Studio: updated document {doc_id}.",
            ip_address=_client_ip(request),
        )
        return doc

    @app.delete("/api/v1/studios/document/{doc_id}")
    def document_delete_route(
        doc_id: str,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            studio_documents.delete_document(settings, user.id, doc_id)
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc
        write_audit_log(
            db, "studio.document.delete", user_id=user.id,
            detail=f"Document Studio: deleted document {doc_id}.",
            ip_address=_client_ip(request),
        )
        return {"deleted": doc_id}

    @app.get("/api/v1/studios/document/{doc_id}/download")
    def document_download_route(doc_id: str, user: User = Depends(_current_owner)):
        try:
            path = studio_documents.document_html_path(settings, user.id, doc_id)
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc
        return FileResponse(path, media_type="text/html", filename=f"{doc_id}.html")

    @app.get("/api/v1/studios/document/{doc_id}/pdf")
    def document_pdf_route(doc_id: str, user: User = Depends(_current_owner)):
        """Real PDF export (v3 §12): the stored HTML rendered through
        Chromium print-to-PDF. A read/export, so it works under the
        Master Lock like the HTML download; a Chromium failure is an
        honest 502, never a fake file."""
        try:
            path = studio_documents.document_html_path(settings, user.id, doc_id)
            pdf = studio_documents.render_pdf(
                path.read_text(encoding="utf-8")
            )
        except (StudioError, StudioNotFound, StudioUnavailable) as exc:
            raise _studio_error_to_http(exc) from exc
        return Response(
            content=pdf,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{doc_id}.pdf"'
            },
        )

    # -- Media Studio ---------------------------------------------------
    @app.get("/api/v1/studios/media/capabilities")
    def media_capabilities_route(user: User = Depends(_current_owner)):
        return studio_media.capabilities()

    @app.post("/api/v1/studios/media/upload", status_code=201)
    async def media_upload_route(
        request: Request,
        file: UploadFile = File(...),
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            name = _safe_filename(file.filename)
        except WorkspaceValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        data = bytearray()
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > 10 * 1024 * 1024:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Upload is too large: maximum 10 MB.",
                )
        try:
            meta = studio_media.store_upload(settings, user.id, name, bytes(data))
        except StudioError as exc:
            raise _studio_error_to_http(exc) from exc
        write_audit_log(
            db, "studio.media.upload", user_id=user.id,
            detail=f"Media Studio: uploaded {name} ({len(data)} bytes).",
            ip_address=_client_ip(request),
        )
        return meta

    @app.get("/api/v1/studios/media")
    def media_list_route(user: User = Depends(_current_owner)):
        return {"media": studio_media.list_media(settings, user.id)}

    @app.get("/api/v1/studios/media/{media_id}")
    def media_get_route(media_id: str, user: User = Depends(_current_owner)):
        try:
            return studio_media.get_media(settings, user.id, media_id)
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc

    @app.get("/api/v1/studios/media/{media_id}/file")
    def media_file_route(media_id: str, user: User = Depends(_current_owner)):
        try:
            path = studio_media.media_file_path(settings, user.id, media_id)
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc
        return FileResponse(path)

    @app.get("/api/v1/studios/media/{media_id}/thumbnail")
    def media_thumbnail_route(
        media_id: str,
        width: int = 320,
        user: User = Depends(_current_owner),
    ):
        try:
            thumb = studio_media.make_thumbnail(settings, user.id, media_id, width=width)
        except (StudioError, StudioNotFound, StudioUnavailable) as exc:
            raise _studio_error_to_http(exc) from exc
        return FileResponse(thumb, media_type="image/jpeg")

    @app.post("/api/v1/studios/media/{media_id}/resize")
    def media_resize_route(
        media_id: str,
        req: MediaResizeRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            out = studio_media.resize_image(
                settings, user.id, media_id, width=req.width, height=req.height
            )
        except (StudioError, StudioNotFound, StudioUnavailable) as exc:
            raise _studio_error_to_http(exc) from exc
        write_audit_log(
            db, "studio.media.resize", user_id=user.id,
            detail=f"Media Studio: resized {media_id} to {req.width}x{req.height}.",
            ip_address=_client_ip(request),
        )
        return out

    @app.delete("/api/v1/studios/media/{media_id}")
    def media_delete_route(
        media_id: str,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            studio_media.delete_media(settings, user.id, media_id)
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc
        write_audit_log(
            db, "studio.media.delete", user_id=user.id,
            detail=f"Media Studio: deleted media {media_id}.",
            ip_address=_client_ip(request),
        )
        return {"deleted": media_id}

    # -- Islamic Studio -------------------------------------------------
    @app.get("/api/v1/studios/islamic/qaris")
    def islamic_qaris_route(user: User = Depends(_current_owner)):
        return {"qaris": studio_islamic.QARIS}

    @app.get("/api/v1/studios/islamic/hadith-editions")
    def islamic_hadith_editions_route(user: User = Depends(_current_owner)):
        return {"editions": studio_islamic.HADITH_EDITIONS}

    @app.get("/api/v1/studios/islamic/duas")
    def islamic_duas_route(user: User = Depends(_current_owner)):
        return {"duas": studio_islamic.list_duas()}

    @app.get("/api/v1/studios/islamic/scholars")
    def islamic_scholars_route(user: User = Depends(_current_owner)):
        return {"scholars": studio_islamic.SCHOLARS}

    @app.get("/api/v1/studios/islamic/categories")
    def islamic_categories_route(user: User = Depends(_current_owner)):
        return {
            "categories": studio_islamic.CATEGORIES,
            "note": "General guidance — not a cited source, not a fatwa.",
        }

    @app.get("/api/v1/studios/islamic/quran/ayah")
    def islamic_ayah_route(
        surah: int,
        ayah: int,
        user: User = Depends(_current_owner),
    ):
        try:
            return studio_islamic.fetch_ayah(surah, ayah)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        except studio_islamic.IslamicSourceError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc

    @app.get("/api/v1/studios/islamic/quran/surah/{surah}")
    def islamic_surah_route(surah: int, user: User = Depends(_current_owner)):
        try:
            return studio_islamic.fetch_surah(surah)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        except studio_islamic.IslamicSourceError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc

    @app.get("/api/v1/studios/islamic/quran/search")
    def islamic_quran_search_route(q: str, user: User = Depends(_current_owner)):
        try:
            return studio_islamic.search_quran(q)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        except studio_islamic.IslamicSourceError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc

    @app.get("/api/v1/studios/islamic/hadith/{edition}/{number}")
    def islamic_hadith_route(
        edition: str, number: int, user: User = Depends(_current_owner)
    ):
        try:
            return studio_islamic.fetch_hadith(edition, number)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        except studio_islamic.IslamicSourceError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc

    @app.post("/api/v1/studios/islamic/qa")
    def islamic_qa_route(
        req: StudyAskRequest,
        user: User = Depends(_mutating_owner),
    ):
        # General guidance only — labelled as such, never a cited ruling.
        try:
            return studio_islamic.qa_guidance(req.question)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc

    # -- Game Studio ----------------------------------------------------
    @app.get("/api/v1/studios/game/modes")
    def game_modes_route(user: User = Depends(_current_owner)):
        return {"modes": studio_games.MODES, "difficulties": studio_games.DIFFICULTIES}

    @app.post("/api/v1/studios/game", status_code=201)
    def game_create_route(
        req: GameCreateRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            project = studio_games.create_game(
                settings, user.id, idea=req.idea, mode=req.mode,
                difficulty=req.difficulty, title=req.title,
            )
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc
        write_audit_log(
            db, "studio.game.create", user_id=user.id,
            detail=f"Game Studio: created '{project['title']}' ({project['mode']}).",
            ip_address=_client_ip(request),
        )
        return project

    @app.get("/api/v1/studios/game")
    def game_list_route(user: User = Depends(_current_owner)):
        return {"games": studio_games.list_games(settings, user.id)}

    @app.get("/api/v1/studios/game/{game_id}")
    def game_get_route(game_id: str, user: User = Depends(_current_owner)):
        try:
            return studio_games.get_game(settings, user.id, game_id)
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc

    @app.get("/api/v1/studios/game/{game_id}/play")
    def game_play_route(game_id: str, user: User = Depends(_current_owner)):
        try:
            path = studio_games.game_file_path(settings, user.id, game_id, "game.html")
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc
        return FileResponse(path, media_type="text/html")

    @app.get("/api/v1/studios/game/{game_id}/download")
    def game_download_route(game_id: str, user: User = Depends(_current_owner)):
        try:
            path = studio_games.game_file_path(settings, user.id, game_id, "game.zip")
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc
        return FileResponse(
            path, media_type="application/zip", filename=f"{game_id}.zip"
        )

    @app.delete("/api/v1/studios/game/{game_id}")
    def game_delete_route(
        game_id: str,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            studio_games.delete_game(settings, user.id, game_id)
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc
        write_audit_log(
            db, "studio.game.delete", user_id=user.id,
            detail=f"Game Studio: deleted game {game_id}.",
            ip_address=_client_ip(request),
        )
        return {"deleted": game_id}

    # -- Study Studio ---------------------------------------------------
    @app.get("/api/v1/study/levels")
    def study_levels_route(user: User = Depends(_current_owner)):
        return {"levels": studio_study.STUDY_LEVELS}

    @app.get("/api/v1/study/subjects")
    def study_subjects_route(user: User = Depends(_current_owner)):
        return {"subjects": studio_study.STUDY_SUBJECTS}

    @app.post("/api/v1/study/ask")
    def study_ask_route(
        req: StudyAskRequest,
        user: User = Depends(_mutating_owner),
    ):
        # NO-LIE RULE: an answer comes only from a verified source text.
        if not (req.question or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="question must not be empty.",
            )
        try:
            ctx = studio_study.validate_context(
                level_id=req.level_id,
                class_num=req.class_num,
                subject_id=req.subject_id,
            )
        except StudioError as exc:
            raise _studio_error_to_http(exc) from exc
        source_lines: list[str] = []
        citation = ""
        if req.source_text and req.source_text.strip():
            source_lines = studio_study.split_source_lines(req.source_text)
            citation = "from your pasted text"
        elif req.book_id:
            book = studio_library.book_by_id(req.book_id)
            if book is None:
                return {
                    "answered": False,
                    "reason": "no_source_text",
                    "message": "No source text available for this book yet — the book's pages have not been seeded from a real PCTB PDF.",
                    "book_id": req.book_id,
                    "context": ctx,
                }
            for page in book.get("pages", []):
                text = str(page.get("text", "")).strip()
                if text:
                    source_lines.append(text)
            citation = f"{book.get('title', book['id'])} (seeded PCTB text)"
        if not source_lines:
            result: dict = {
                "answered": False,
                "reason": "no_source_text",
                "message": "No source text is available for this question yet — no answer was invented.",
                "context": ctx,
            }
            guidance = studio_library.general_guidance(req.question)
            if guidance is not None:
                result["general_guidance"] = guidance
            return result
        try:
            result = studio_study.answer_from_source(
                req.question, source_lines, citation
            )
        except StudioError as exc:
            raise _studio_error_to_http(exc) from exc
        result["context"] = ctx
        if not result.get("answered"):
            guidance = studio_library.general_guidance(req.question)
            if guidance is not None:
                result["general_guidance"] = guidance
        return result

    @app.post("/api/v1/study/revision-plan")
    def study_revision_plan_route(
        req: StudyRevisionPlanRequest,
        user: User = Depends(_mutating_owner),
    ):
        try:
            return studio_study.revision_plan(
                req.exam_month, req.exam_day, req.topics
            )
        except StudioError as exc:
            raise _studio_error_to_http(exc) from exc

    @app.post("/api/v1/study/practice")
    def study_practice_route(
        req: StudyPracticeRequest,
        user: User = Depends(_mutating_owner),
    ):
        return studio_study.practice_from_source(req.source_text, count=req.count)

    @app.get("/api/v1/study/exams")
    def study_exams_list_route(user: User = Depends(_current_owner)):
        return {"exams": studio_study.list_exams(settings, user.id)}

    @app.post("/api/v1/study/exams", status_code=201)
    def study_exams_create_route(
        req: StudyExamRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            exam = studio_study.add_exam(
                settings, user.id, label=req.label,
                month=req.month, day=req.day, subject=req.subject,
            )
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc
        write_audit_log(
            db, "study.exam.create", user_id=user.id,
            detail=f"Study Studio: saved exam '{req.label}'.",
            ip_address=_client_ip(request),
        )
        return exam

    @app.delete("/api/v1/study/exams/{exam_id}")
    def study_exams_delete_route(
        exam_id: str,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            studio_study.delete_exam(settings, user.id, exam_id)
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc
        write_audit_log(
            db, "study.exam.delete", user_id=user.id,
            detail=f"Study Studio: deleted exam {exam_id}.",
            ip_address=_client_ip(request),
        )
        return {"deleted": exam_id}

    @app.post("/api/v1/study/assignment", status_code=201)
    def study_assignment_route(
        req: AssignmentCreateRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # Video link / pasted text → assignment (standing rule): pasted
        # text copied exactly, only name + ID swapped; a video link is
        # used as given, never claimed watched.
        try:
            ctx = studio_study.validate_context(
                level_id=req.level_id,
                class_num=req.class_num,
                subject_id=req.subject_id,
            )
        except StudioError as exc:
            raise _studio_error_to_http(exc) from exc
        study_context = {
            **ctx,
            "topic": req.topic,
            "student_name": req.student_name,
            "roll": req.roll,
        }
        try:
            doc = studio_documents.create_document(
                settings,
                user.id,
                kind="assignment",
                title=req.title,
                fields={
                    "student": req.student_name or "",
                    "roll": req.roll or "",
                    "title": req.topic or req.title,
                    "subject": next(
                        (
                            s["urdu"]
                            for s in studio_study.STUDY_SUBJECTS
                            if s["id"] == req.subject_id
                        ),
                        "",
                    ),
                },
                study_context=study_context,
                source=req.source,
            )
        except (StudioError, StudioNotFound) as exc:
            raise _studio_error_to_http(exc) from exc
        write_audit_log(
            db, "study.assignment.create", user_id=user.id,
            detail=f"Study Studio: assignment '{req.title}' built from study context.",
            ip_address=_client_ip(request),
        )
        return doc

    # -- PCTB Library ---------------------------------------------------
    @app.get("/api/v1/study/library/catalog")
    def library_catalog_route(
        class_label: str | None = None,
        subject: str | None = None,
        user: User = Depends(_current_owner),
    ):
        return {
            "classes": studio_library.CLASSES,
            "portal_url": studio_library.PCTB_PORTAL_URL,
            "mirror_url": studio_library.MIRROR_BASE_URL,
            "books": studio_library.catalog_books(class_label, subject),
            "seeded_books": [
                {"id": b.get("id"), "title": b.get("title")}
                for b in studio_library.seeded_books()
            ],
            "note": (
                "Books are NOT hosted or copied here — the portal link "
                "opens the official free PDF. source_text_available is "
                "true only for books seeded from a real fetched PDF."
            ),
        }

    @app.get("/api/v1/study/library/books")
    def library_books_route(
        class_label: str | None = None,
        subject: str | None = None,
        user: User = Depends(_current_owner),
    ):
        return {"books": studio_library.catalog_books(class_label, subject)}

    @app.post("/api/v1/study/library/ask")
    def library_ask_route(
        req: LibraryAskRequest,
        user: User = Depends(_mutating_owner),
    ):
        if not (req.question or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="question must not be empty.",
            )
        if req.book_id is None and req.class_label is None and req.subject is None:
            return {
                "answered": False,
                "reason": "no_source_text",
                "message": "No source text available for this book yet — no PCTB book pages have been seeded from a real PDF.",
                "book_id": None,
            }
        book_id = req.book_id
        if book_id is None:
            # Resolve class+subject to the catalog book id.
            subject = req.subject or ""
            book_id = f"pctb-{req.class_label}-{subject}"
        try:
            result = studio_library.ask_from_sources(req.question, book_id=book_id)
        except StudioError as exc:
            raise _studio_error_to_http(exc) from exc
        if not result.get("answered"):
            guidance = studio_library.general_guidance(req.question)
            if guidance is not None:
                result["general_guidance"] = guidance
        return result

    # -- Map (v3 §11) ---------------------------------------------------
    @app.get("/api/v1/map/cities")
    def map_cities_route(user: User = Depends(_current_owner)):
        return {
            "cities": map_tools.MAJOR_CITIES,
            "source": "Coordinates verified live against Nominatim (OpenStreetMap) on 2026-11-30.",
            "note": "The layer shows each city WITH its name — never dots alone.",
        }

    @app.post("/api/v1/map/route")
    def map_route_route(
        req: MapRouteRequest,
        user: User = Depends(_mutating_owner),
    ):
        try:
            return map_tools.route_between(req.from_place, req.to_place)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc

    @app.get("/api/v1/map/geocode")
    def map_geocode_route(
        q: str,
        user: User = Depends(_current_owner),
    ):
        # Backend fallback for the browser's direct Nominatim call.
        # 1 req/s usage policy is enforced in world_map/tools.py.
        try:
            results = map_tools.geocode(q)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        except RuntimeError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc
        return {"query": q, "results": results, "source": "Nominatim / OpenStreetMap"}

    # -- Side Browser (v3 §14) ------------------------------------------
    @app.get("/api/v1/side-browser")
    def side_browser_status_route(user: User = Depends(_current_owner)):
        # Never launches a browser: the USER workspace status only.
        state = workspace_manager.status(USER_WORKSPACE_NAME)
        return {
            "workspace": "USER",
            "status": state["status"],
            "current_url": state["current_url"],
            "current_title": state["current_title"],
            "isolated_from_agents": True,
            "blocked_embed_hosts": list(studio_side_browser.BLOCKED_EMBED_HOSTS),
            "note": (
                "Your own browser panel — a dedicated workspace, "
                "isolated from all seven agents. YouTube, Facebook, "
                "Instagram, TikTok and the other listed hosts refuse "
                "embedding and open in a new tab instead."
            ),
        }

    @app.get("/api/v1/side-browser/wiki-search")
    def side_browser_wiki_search_route(
        q: str,
        user: User = Depends(_current_owner),
    ):
        try:
            results = studio_side_browser.search_wikipedia(q)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        except RuntimeError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc
        return {"query": q, "results": results, "source": "Wikipedia OpenSearch"}

    @app.post("/api/v1/side-browser/navigate", response_model=WorkspaceResponse)
    def side_browser_navigate_route(
        req: WorkspaceNavigateRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # The owner browsing directly — no agent permission is involved.
        # Embed-forbidden hosts are reported honestly (the PWA shows
        # the new-tab escape); the navigation itself still runs, so a
        # screenshot/read of the block page is real, never faked.
        try:
            state = workspace_manager.navigate(USER_WORKSPACE_NAME, req.url)
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db, "side_browser.navigate", user_id=user.id,
            detail=f"Side Browser: navigated to {req.url}.",
            ip_address=_client_ip(request),
        )
        return _workspace_response(state)

    @app.post("/api/v1/side-browser/search", response_model=WorkspaceSearchResponse)
    def side_browser_search_route(
        req: WorkspaceSearchRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # Wikipedia search through the user's OWN workspace (real
        # browser search, like the agent workspaces).
        engine = (req.engine or "wikipedia").strip().lower()
        if engine not in ("duckduckgo", "bing", "wikipedia"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="engine must be 'duckduckgo', 'bing' or 'wikipedia'.",
            )
        try:
            outcome = workspace_manager.search(
                USER_WORKSPACE_NAME, req.query, engine=engine
            )
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db, "side_browser.search", user_id=user.id,
            detail=f"Side Browser: searched for {req.query.strip()!r} ({engine}).",
            ip_address=_client_ip(request),
        )
        state = workspace_manager.status(USER_WORKSPACE_NAME)
        return WorkspaceSearchResponse(
            agent=USER_WORKSPACE_NAME,
            query=req.query.strip(),
            engine=state["results_engine"],
            status=state["status"],
            task_status="done",
            task_id=None,
            results=[
                WorkspaceSearchResult(**entry) for entry in state["results"]
            ],
            result_count=state["result_count"],
            current_url=state["current_url"],
            current_title=state["current_title"],
        )

    @app.post("/api/v1/side-browser/read", response_model=WorkspaceReadResponse)
    def side_browser_read_route(
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            outcome = workspace_manager.read_page(USER_WORKSPACE_NAME)
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db, "side_browser.read", user_id=user.id,
            detail=f"Side Browser: read page {outcome['url']}.",
            ip_address=_client_ip(request),
        )
        return WorkspaceReadResponse(**outcome)

    @app.get("/api/v1/side-browser/screenshot")
    def side_browser_screenshot_route(user: User = Depends(_current_owner)):
        try:
            png = workspace_manager.screenshot(USER_WORKSPACE_NAME)
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        return Response(content=png, media_type="image/png")

    @app.post("/api/v1/side-browser/share", response_model=WorkspaceShareResponse)
    def side_browser_share_route(
        req: SideBrowserShareRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _agent_or_404(req.to_agent)
        try:
            outcome = workspace_manager.share_results(
                USER_WORKSPACE_NAME, req.to_agent, note=req.note
            )
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db, "side_browser.share", user_id=user.id,
            detail=f"Side Browser shared results with {req.to_agent.upper()}.",
            ip_address=_client_ip(request),
        )
        return WorkspaceShareResponse(
            agent=outcome["agent"],
            from_agent=outcome["from_agent"],
            note=outcome["note"],
            shared_results_count=outcome["shared_results_count"],
        )

    @app.post("/api/v1/side-browser/close", response_model=WorkspaceResponse)
    def side_browser_close_route(
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        try:
            state = workspace_manager.close(USER_WORKSPACE_NAME)
        except WorkspaceError as exc:
            raise _workspace_error_to_http(exc) from exc
        write_audit_log(
            db, "side_browser.close", user_id=user.id,
            detail="Side Browser closed.",
            ip_address=_client_ip(request),
        )
        return _workspace_response(state)


    # --- Master Plan 2 v3, Phase 5: seven agents + Central Agent Controller
    # (v3 §4/§5, supplement §1/§4/§5/§6) -------------------------------
    # Versioned surface over the REUSED Plan 1 machinery (agents/roster,
    # agents/service, core_brain planning/brain, the Phase 7 task engine,
    # the Phase 8 workspaces, Phase 13 permissions/lock). Reads need any
    # authenticated user (scoped to the caller); every mutation is
    # owner-only, refuses with 423 while the Master Lock is on, and
    # refuses agent contexts on the control surfaces (agents can never
    # change their own state or permissions).

    def _v1_agent_response(
        user: User, db: SASession, name: str
    ) -> V1AgentResponse:
        definition = _agent_or_404(name)
        service = _agents_service(user, db, settings)
        info = service.status_for(definition.name)
        control_state = get_agent_state(db, user.id, definition.name)
        # While halted the lifecycle state IS the status; while running
        # it is the workload (idle/working) from the open-task rows.
        status = control_state if control_state != "running" else info["status"]
        recent = service.task_history(agent_name=definition.name, limit=10)
        return V1AgentResponse(
            **definition.as_dict(status=status, open_task_count=info["open_task_count"]),
            control_state=control_state,
            workspace=workspace_manager.status(definition.name),
            permissions=get_agent_permissions(db, user.id, definition.name),
            recent_tasks=[_agent_task_response(row) for row in recent],
        )

    @app.get("/api/v1/agents", response_model=list[V1AgentResponse])
    def list_v1_agents_route(
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        states = agent_states(db, user.id)
        service = _agents_service(user, db, settings)
        out: list[V1AgentResponse] = []
        for agent in service.roster():
            info = service.status_for(agent.name)
            control_state = states[agent.name]
            status = control_state if control_state != "running" else info["status"]
            out.append(
                V1AgentResponse(
                    **agent.as_dict(status=status, open_task_count=info["open_task_count"]),
                    control_state=control_state,
                    workspace=workspace_manager.status(agent.name),
                    permissions=get_agent_permissions(db, user.id, agent.name),
                )
            )
        return out

    @app.get("/api/v1/agents/{name}", response_model=V1AgentResponse)
    def get_v1_agent_route(
        name: str,
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        return _v1_agent_response(user, db, name)

    def _do_agent_lifecycle(
        name: str,
        action: str,
        req: AgentControlRequest | None,
        request: Request,
        user: User,
        db: SASession,
    ) -> V1AgentResponse:
        definition = _agent_or_404(name)
        _reject_agent_context(
            request, db, user, f"{action} agent {definition.name}"
        )
        if action == "stop" and (req is None or req.confirm is not True):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Stopping an agent requires explicit confirmation: pass confirm=true.",
            )
        try:
            set_agent_state(
                db,
                user.id,
                definition.name,
                action,
                by=user.username,
                ip_address=_client_ip(request),
            )
        except AgentControlTransitionError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc
        return _v1_agent_response(user, db, definition.name)

    @app.post("/api/v1/agents/{name}/start", response_model=V1AgentResponse)
    def start_v1_agent_route(
        name: str,
        request: Request,
        req: AgentControlRequest | None = None,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        return _do_agent_lifecycle(name, "start", req, request, user, db)

    @app.post("/api/v1/agents/{name}/pause", response_model=V1AgentResponse)
    def pause_v1_agent_route(
        name: str,
        request: Request,
        req: AgentControlRequest | None = None,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        return _do_agent_lifecycle(name, "pause", req, request, user, db)

    @app.post("/api/v1/agents/{name}/resume", response_model=V1AgentResponse)
    def resume_v1_agent_route(
        name: str,
        request: Request,
        req: AgentControlRequest | None = None,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        return _do_agent_lifecycle(name, "resume", req, request, user, db)

    @app.post("/api/v1/agents/{name}/stop", response_model=V1AgentResponse)
    def stop_v1_agent_route(
        name: str,
        request: Request,
        req: AgentControlRequest | None = None,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        return _do_agent_lifecycle(name, "stop", req, request, user, db)

    # --- Central Agent Controller (v3 §5) -------------------------------

    @app.get("/api/v1/controller/routing")
    def controller_routing_route(user: User = Depends(_current_user)):
        return routing_table()

    @app.post("/api/v1/controller/decompose")
    def controller_decompose_route(
        req: DecomposeRequest,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # _mutating_owner (not _current_user): decompose is a POST, and
        # the Master Lock rule is mechanical — EVERY mutating route
        # depends on it (enforced by
        # tests/security/test_api_lock.py). While locked it 423s, like
        # every other POST. It still writes nothing and runs nothing.
        controller = AgentController(db, user.id, settings=settings, workspace_manager=workspace_manager)
        try:
            return controller.decompose(req.request)
        except ControllerValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc

    @app.post(
        "/api/v1/controller/tasks",
        response_model=ControllerTaskResponse,
        status_code=status.HTTP_201_CREATED,
    )
    def controller_submit_route(
        req: ControllerSubmitRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        if req.persona is not None and not is_valid_persona(req.persona.strip().lower()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="persona must be 'unique' or 'unica'.",
            )
        # Phase 13: an agent context submitting Controller work needs
        # the "tasks" permission (same as /api/tasks/distribute); the
        # engine enforces per-subtask permissions itself (and the
        # Master Lock, via _mutating_owner above).
        _agent_permission(request, db, user, "tasks", "submit a controller task")
        controller = AgentController(db, user.id, settings=settings, workspace_manager=workspace_manager)
        try:
            return ControllerTaskResponse(
                **controller.submit(
                    req.request,
                    persona=(req.persona or "unica").strip().lower(),
                )
            )
        except ControllerValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        except EngineLockedError as exc:
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED, detail=str(exc)
            ) from exc
        except EngineValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        except TaskEngineError as exc:
            # No agent is available (all paused/stopped, or none holds
            # the needed permission) — a conflict, not a server error.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc

    @app.get("/api/v1/controller/tasks", response_model=list[ControllerTaskResponse])
    def controller_list_tasks_route(
        limit: int = 50,
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        controller = AgentController(db, user.id, settings=settings, workspace_manager=workspace_manager)
        return [
            ControllerTaskResponse(**entry)
            for entry in controller.list_tasks(limit=limit)
        ]

    @app.get("/api/v1/controller/tasks/{task_id}", response_model=ControllerTaskResponse)
    def controller_get_task_route(
        task_id: int,
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        controller = AgentController(db, user.id, settings=settings, workspace_manager=workspace_manager)
        try:
            return ControllerTaskResponse(**controller.get_task(task_id))
        except ControllerNotFound as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
            ) from exc

    @app.get("/api/v1/controller/handoffs", response_model=list[HandoffResponse])
    def controller_handoffs_route(
        task_id: int | None = None,
        limit: int = 50,
        user: User = Depends(_current_user),
        db: SASession = Depends(get_db),
    ):
        controller = AgentController(db, user.id, settings=settings, workspace_manager=workspace_manager)
        return [
            HandoffResponse(**entry)
            for entry in controller.handoffs(task_id=task_id, limit=limit)
        ]

    @app.get("/api/v1/controller/tools")
    def controller_tools_route(user: User = Depends(_current_user)):
        return {"tools": [entry.as_dict() for entry in list_tool_entries()]}

    @app.post("/api/v1/controller/tools/{tool}/call", response_model=ToolCallResponse)
    def controller_tool_call_route(
        tool: str,
        req: ToolCallRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        if req.agent is not None and not is_valid_agent(req.agent.strip()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown agent {req.agent!r}.",
            )
        header_agent = _agent_header(request)
        body_agent = req.agent.strip().upper() if req.agent else None
        if header_agent is not None and body_agent is not None and body_agent != header_agent:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Agent {header_agent} cannot call tools as {body_agent}.",
            )
        agent = header_agent or body_agent
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        registry = PermissionCheckedToolRegistry(documents_base_dir=repo_root)
        try:
            result = registry.call(
                db,
                user.id,
                tool,
                args=req.args,
                agent_name=agent,
                is_owner=user.is_owner,
                ip_address=_client_ip(request),
            )
        except ToolNotFound as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
            ) from exc
        except ToolPermissionDenied as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
            ) from exc
        except ToolTimeout as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)
            ) from exc
        except ToolCallFailed as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc
        return ToolCallResponse(tool=tool, agent=agent, result=str(result))

    @app.post("/api/v1/controller/restore")
    def controller_restore_route(
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "restore interrupted tasks")
        controller = AgentController(db, user.id, settings=settings, workspace_manager=workspace_manager)
        return controller.restore()

    # --- Core Brain (Phase 3, plan §8) -----------------------------------

    @app.get("/api/brain/providers", response_model=list[ProviderResponse])
    def list_providers(user: User = Depends(_current_user)):
        # describe_providers never includes any API key — only whether a
        # provider is configured and which one is active.
        return describe_providers(settings)

    @app.post("/api/brain/chat", response_model=BrainChatResponse)
    def brain_chat(
        req: BrainChatRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # A chat turn starts work — it is refused while the Master Lock
        # is on, and an agent context may never chat as the owner.
        _reject_agent_context(request, db, user, "chat as the owner")
        # Resolve the answering persona: an explicit value selects that
        # persona for this turn only (400 if unknown) and never changes
        # the stored default. Otherwise, a message that names the other
        # assistant reaches it (MP2 Phase 4, v3 §3): a switch request
        # ("switch to UNIQUE", "یونیکا کو بلاؤ", bare "UNIQUE") answers
        # as the named persona AND persists it as the new default; a
        # leading address ("UNIQUE, …", "یونیکا، …") answers as the
        # named persona for this turn only. Anything else is answered
        # by the active persona — the last preference (first-run
        # default UNICA until switched).
        if req.persona is not None:
            persona = req.persona.strip().lower()
            if not is_valid_persona(persona):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="persona must be 'unique' or 'unica'.",
                )
        else:
            invocation = detect_name_invocation(req.message)
            if invocation is not None and invocation.kind == "switch":
                _, persona = _do_persona_switch(
                    db, user, request, invocation.persona
                )
            elif invocation is not None:
                persona = invocation.persona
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
            muted=current.muted,
        )

    @app.get("/api/voice/status")
    def voice_status_route(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        return voice_service.status(_voice_prefs(db, user.id))

    # Phase 7 (v3 §7): the unversioned and versioned voice routes share
    # ONE implementation each — the v1 routes below call these helpers,
    # so the two surfaces can never disagree.

    def _apply_voice_settings(
        req: VoiceSettingsRequest, request: Request, user: User, db: SASession
    ) -> VoiceSettingsResponse:
        """Validate + persist per-persona speed/volume/pitch/mute."""
        # Voice settings are settings: owner-only, audited (Phase 13).
        _reject_agent_context(request, db, user, "change voice settings")
        persona = (req.persona or "").strip().lower()
        if not is_valid_persona(persona):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="persona must be 'unique' or 'unica'.",
            )
        if (
            req.rate is None
            and req.volume is None
            and req.pitch is None
            and req.muted is None
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide at least one of 'rate', 'volume', 'pitch' or 'muted'.",
            )
        if req.muted is not None and not isinstance(req.muted, bool):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="'muted' must be true or false.",
            )
        prefs = _voice_prefs(db, user.id)
        try:
            updated = voice_service.update_settings(
                persona,
                prefs,
                rate=req.rate,
                volume=req.volume,
                pitch=req.pitch,
                muted=req.muted,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        memory_service = MemoryService(db, user.id)
        for key, value in updated.to_prefs().items():
            memory_service.set_preference(key, value)
        write_audit_log(
            db,
            "voice.settings_changed",
            user_id=user.id,
            detail=(
                f"Voice settings changed for {persona}: "
                + ", ".join(f"{k}={v}" for k, v in updated.to_prefs().items())
                + "."
            ),
            ip_address=_client_ip(request),
        )
        return _voice_settings_response(persona, _voice_prefs(db, user.id))

    @app.post("/api/voice/settings", response_model=VoiceSettingsResponse)
    def set_voice_settings_route(
        req: VoiceSettingsRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        return _apply_voice_settings(req, request, user, db)

    async def _synthesize_response(
        req: VoiceSynthesizeRequest, request: Request, user: User, db: SASession
    ) -> StreamingResponse:
        """Synthesise ``req.text`` in the persona's locked voice.

        Pulls the FIRST chunk before answering: if every provider
        fails, the client gets a real 502 naming the providers
        instead of a 200 with an empty body.
        """
        # Speaking needs the "voice" permission for an agent context.
        _agent_permission(request, db, user, "voice", "synthesize speech")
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

    @app.post("/api/voice/synthesize")
    async def synthesize_voice_route(
        req: VoiceSynthesizeRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        return await _synthesize_response(req, request, user, db)

    async def _synthesize_with_lipsync_response(
        req: VoiceSynthesizeWithLipsyncRequest,
        request: Request,
        user: User,
        db: SASession,
    ) -> VoiceSynthesizeWithLipsyncResponse:
        """Synthesise ``req.text`` and return audio + lip-sync metadata.

        Phase 13 (re-audit item 8): same validation + honesty rules as
        ``_synthesize_response`` — bad input is a 400; every provider
        failing is a 502 naming the providers, never a 200 with empty
        audio — except when muted, where empty audio is the honest
        answer (the service calls no provider at all then).
        """
        # Speaking needs the "voice" permission for an agent context.
        _agent_permission(request, db, user, "voice", "synthesize speech")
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
        settings = voice_service.get_settings(persona, prefs)
        try:
            result = await voice_service.synthesize_with_lipsync(
                settings, text, req.emotion
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        except (TTSError, VoiceProviderUnavailable) as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc
        if not result["muted"] and not result["audio"]:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Synthesis returned no audio.",
            )
        return VoiceSynthesizeWithLipsyncResponse(
            provider=result["provider"],
            media_type=result["media_type"],
            audio_base64=base64.b64encode(result["audio"]).decode("ascii"),
            muted=result["muted"],
            visemes=result["visemes"],
            duration_s=result["duration_s"],
            emotion=result["emotion"],
            expression=result["expression"],
        )

    @app.post(
        "/api/voice/synthesize-with-lipsync",
        response_model=VoiceSynthesizeWithLipsyncResponse,
    )
    async def synthesize_with_lipsync_route(
        req: VoiceSynthesizeWithLipsyncRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        return await _synthesize_with_lipsync_response(req, request, user, db)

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
        # Phase 13: a voice call is live work — refused while the
        # Master Lock is on (close code 4423, "locked").
        if is_locked(db, user.id):
            await websocket.close(code=4423)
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

        # Phase 7 (v3 §7/§9, T-30): scripted voice commands. Runs in a
        # worker thread (blocking DB work, same pattern as _answer
        # above). Returns the session's command dict, or None for
        # ordinary conversation (the brain then answers).
        def _execute_voice_command(spoken: str) -> dict | None:
            command = parse_voice_command(spoken)
            if command is None:
                return None
            if command.action == "stop":
                return {
                    "reply": "Stopped.",
                    "event": {"action": "stop"},
                }
            if command.action == "switch_persona":
                target = command.target
                previous = get_active_persona(db, user.id)
                set_active_persona(db, user.id, target)
                write_audit_log(
                    db,
                    event="persona_switch",
                    user_id=user.id,
                    detail=(
                        f"Active persona switched from {previous} to "
                        f"{target} (voice command)."
                    ),
                )
                name = "UNICA" if target == "unica" else "UNIQUE"
                return {
                    "reply": f"Switching to {name} — she will answer from now on."
                    if target == "unica"
                    else f"Switching to {name} — he will answer from now on.",
                    "event": {"action": "switch_persona", "persona": target},
                }
            if command.action == "set_alarm":
                parsed = command.alarm  # AlarmParseResult, never None here
                assert parsed is not None
                if not parsed.complete:
                    return {
                        "reply": parsed.question,
                        "event": {
                            "action": "set_alarm",
                            "status": "needs_clarification",
                            "missing": parsed.missing,
                        },
                    }
                alarm, _ = AlarmService(db, user.id).create_from_text(
                    spoken, persona=get_active_persona(db, user.id)
                )
                assert alarm is not None  # complete parse always saves
                write_audit_log(
                    db,
                    event="alarm.created",
                    user_id=user.id,
                    detail=(
                        f"Alarm set by voice for {alarm['fire_at']} "
                        f"({alarm['purpose']})."
                    ),
                )
                shown = alarm_to_dict(alarm, get_active_persona(db, user.id))
                return {
                    "reply": (
                        f"Alarm set for {shown['fire_at_display']} — "
                        f"{alarm['purpose']}."
                    ),
                    "event": {
                        "action": "set_alarm",
                        "status": "created",
                        "alarm": shown,
                    },
                }
            if command.action == "search":
                return {
                    "reply": f"Searching for {command.target}.",
                    "event": {"action": "search", "query": command.target},
                }
            if command.action == "open_studio":
                # Master Plan 2 v3, Phase 8 (§12/§13/§11): every studio
                # target is LIVE now — the PWA opens the real screen.
                # (voice.commands.open_studio_event, unit-tested.)
                return open_studio_event(command)
            return None

        async def _handle_command(spoken: str) -> dict | None:
            return await asyncio.to_thread(_execute_voice_command, spoken)

        session = voice_service.new_session(
            active_persona, prefs, answer=_answer, command_handler=_handle_command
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
                            requested,
                            _voice_prefs(db, user.id),
                            answer=_answer,
                            command_handler=_handle_command,
                        )
                        if isinstance(data.get("wake_word"), bool):
                            session.set_wake_word_enabled(data["wake_word"])
                        drain_task = asyncio.create_task(_drain_audio())
                        await websocket.send_json(session.start_listening())
                    else:
                        await websocket.send_json(
                            {
                                "type": "error",
                                "detail": "persona must be 'unique' or 'unica'.",
                            }
                        )
                elif kind == "wake_word":
                    # Phase 7 (v3 §8): arm/disarm "Hey Unique" mid-call.
                    # Session-only — the stored preference changes
                    # through POST /api/v1/voice/wake-word, not here.
                    if not isinstance(data.get("enabled"), bool):
                        await websocket.send_json(
                            {
                                "type": "error",
                                "detail": "'enabled' must be true or false.",
                            }
                        )
                    else:
                        await websocket.send_json(
                            session.set_wake_word_enabled(data["enabled"])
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

    # --- Master Plan 2 v3, Phase 7: /api/v1 voice + wake word + alarms
    # (v3 §7/§8/§9/§18) ------------------------------------------------
    # Voice chain (Edge → Gemini → Piper, locked voices per persona),
    # the fixed "Hey Unique" wake word, alarms, and the offline matrix
    # — all on the versioned surface. The unversioned /api/voice/*
    # routes above stay untouched and share the same helpers.
    # Auth matrix, same as every v1 surface: no token 401, non-owner
    # 403, unknown persona/alarm 400/404, Master Lock 423 on mutations
    # (reads still work). Alarm firing (POST .../check) is a mutation
    # (pending -> fired), so it uses _mutating_owner like every other
    # mutating route — the Master Lock introspection test enforces
    # this, and the emergency-stop contract is that a lock halts
    # automation. A locked alarm is NOT lost: it stays pending and
    # fires on the next check after unlock.

    @app.get("/api/v1/voice/status")
    def voice_v1_status_route(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        return voice_service.status(_voice_prefs(db, user.id))

    @app.post("/api/v1/voice/settings", response_model=VoiceSettingsResponse)
    def set_voice_v1_settings_route(
        req: VoiceSettingsRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        return _apply_voice_settings(req, request, user, db)

    @app.post("/api/v1/voice/synthesize")
    async def synthesize_voice_v1_route(
        req: VoiceSynthesizeRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        return await _synthesize_response(req, request, user, db)

    @app.post(
        "/api/v1/voice/synthesize-with-lipsync",
        response_model=VoiceSynthesizeWithLipsyncResponse,
    )
    async def synthesize_with_lipsync_v1_route(
        req: VoiceSynthesizeWithLipsyncRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        return await _synthesize_with_lipsync_response(req, request, user, db)

    @app.get("/api/v1/voice/offline")
    def voice_v1_offline_route(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        return describe_offline(voice_service)

    @app.get("/api/v1/voice/wake-word", response_model=WakeWordResponse)
    def get_wake_word_route(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        config = voice_service.get_wake_word_config(_voice_prefs(db, user.id))
        return WakeWordResponse(
            wake_word=WAKE_WORD,
            enabled=config.enabled,
            persona=config.persona,
        )

    @app.post("/api/v1/voice/wake-word", response_model=WakeWordResponse)
    def set_wake_word_route(
        req: WakeWordRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "change the wake word")
        if req.enabled is None and req.persona is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide 'enabled' or 'persona'.",
            )
        prefs = _voice_prefs(db, user.id)
        try:
            updated = voice_service.update_wake_word_config(
                prefs, enabled=req.enabled, persona=req.persona
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        memory_service = MemoryService(db, user.id)
        for key, value in updated.to_prefs().items():
            memory_service.set_preference(key, value)
        write_audit_log(
            db,
            "voice.wake_word_changed",
            user_id=user.id,
            detail=(
                f"Wake word 'Hey Unique': enabled={updated.enabled}, "
                f"persona={updated.persona or 'active'}."
            ),
            ip_address=_client_ip(request),
        )
        return WakeWordResponse(
            wake_word=WAKE_WORD,
            enabled=updated.enabled,
            persona=updated.persona,
        )

    def _alarm_service(user: User, db: SASession) -> AlarmService:
        return AlarmService(db, user.id)

    @app.get("/api/v1/alarms")
    def list_alarms_route(
        include_done: bool = False,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        active = get_active_persona(db, user.id)
        return [
            alarm_to_dict(row, active)
            for row in _alarm_service(user, db).list(include_done=include_done)
        ]

    @app.post("/api/v1/alarms")
    def create_alarm_route(
        req: AlarmCreateRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "manage alarms")
        service = _alarm_service(user, db)
        active = get_active_persona(db, user.id)
        if req.text and (req.text or "").strip():
            # Voice form: parse first — an incomplete request is
            # answered with its clarification question and NOTHING is
            # saved (v3 §9: ask for the missing detail first).
            alarm, parsed = service.create_from_text(
                req.text, persona=active
            )
            if alarm is None:
                return JSONResponse(
                    status_code=status.HTTP_200_OK,
                    content={
                        "status": "needs_clarification",
                        "missing": parsed.missing,
                        "question": parsed.question,
                    },
                )
            write_audit_log(
                db,
                "alarm.created",
                user_id=user.id,
                detail=(
                    f"Alarm set by voice for {alarm['fire_at']} "
                    f"({alarm['purpose']})."
                ),
                ip_address=_client_ip(request),
            )
            return JSONResponse(
                status_code=status.HTTP_201_CREATED,
                content={"status": "created", "alarm": alarm_to_dict(alarm, active)},
            )
        if req.fire_at and (req.purpose or "").strip():
            # Manual form: an explicit ISO fire time + purpose.
            try:
                fire_at = datetime.fromisoformat(req.fire_at.replace("Z", "+00:00"))
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"'fire_at' must be ISO-8601: {exc}",
                ) from exc
            if fire_at.tzinfo is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="'fire_at' must include a timezone.",
                )
            persona = (req.persona or "").strip().lower()
            if persona not in ("unique", "unica", ""):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="persona must be 'unique', 'unica' or empty.",
                )
            try:
                alarm = service.create(
                    fire_at, req.purpose.strip(), persona=persona, source="manual"
                )
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
                ) from exc
            write_audit_log(
                db,
                "alarm.created",
                user_id=user.id,
                detail=(
                    f"Alarm set manually for {alarm['fire_at']} "
                    f"({alarm['purpose']})."
                ),
                ip_address=_client_ip(request),
            )
            return JSONResponse(
                status_code=status.HTTP_201_CREATED,
                content={"status": "created", "alarm": alarm_to_dict(alarm, active)},
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Provide 'text' (a voice alarm request) or 'fire_at' + "
                "'purpose'."
            ),
        )

    @app.get("/api/v1/alarms/due")
    def due_alarms_route(
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        # Read-only: lists due alarms WITHOUT firing them. Firing is
        # POST /api/v1/alarms/check (idempotent — a fired alarm is
        # never returned again).
        active = get_active_persona(db, user.id)
        return [
            alarm_to_dict(row, active)
            for row in _alarm_service(user, db).due()
        ]

    @app.post("/api/v1/alarms/check")
    def check_alarms_route(
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        """Fire every due alarm (mark fired, return with wake message).

        The PWA polls this while the app is open — the honest limit is
        that a closed app polls nothing, so an alarm fires only while
        the laptop is on and the app is open. While the Master Lock is
        on this returns 423 (firing is a mutation); the alarm stays
        pending and fires on the next check after unlock.
        """
        active = get_active_persona(db, user.id)
        fired = _alarm_service(user, db).check_and_fire()
        for row in fired:
            write_audit_log(
                db,
                "alarm.fired",
                user_id=user.id,
                detail=f"Alarm fired for {row['fire_at']} ({row['purpose']}).",
                ip_address=_client_ip(request),
            )
        return {"fired": [alarm_to_dict(row, active) for row in fired]}

    @app.get("/api/v1/alarms/{alarm_id}")
    def get_alarm_route(
        alarm_id: str,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        row = _alarm_service(user, db).get(alarm_id)
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No alarm {alarm_id}.",
            )
        return alarm_to_dict(row, get_active_persona(db, user.id))

    @app.delete("/api/v1/alarms/{alarm_id}")
    def cancel_alarm_route(
        alarm_id: str,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "manage alarms")
        service = _alarm_service(user, db)
        row = service.get(alarm_id)
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No alarm {alarm_id}.",
            )
        updated = service.cancel(alarm_id)
        if updated is None:
            current = service.get(alarm_id)
            current_status = current["status"] if current else "unknown"
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Alarm {alarm_id} is {current_status} and cannot be cancelled.",
            )
        write_audit_log(
            db,
            "alarm.cancelled",
            user_id=user.id,
            detail=f"Alarm {alarm_id} cancelled ({updated['purpose']}).",
            ip_address=_client_ip(request),
        )
        return {"status": "cancelled", "alarm": alarm_to_dict(updated, get_active_persona(db, user.id))}

    @app.post("/api/v1/alarms/{alarm_id}/dismiss")
    def dismiss_alarm_route(
        alarm_id: str,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "manage alarms")
        service = _alarm_service(user, db)
        row = service.get(alarm_id)
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No alarm {alarm_id}.",
            )
        updated = service.dismiss(alarm_id)
        if updated is None:
            current = service.get(alarm_id)
            current_status = current["status"] if current else "unknown"
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Alarm {alarm_id} is {current_status} and cannot be dismissed.",
            )
        write_audit_log(
            db,
            "alarm.dismissed",
            user_id=user.id,
            detail=f"Alarm {alarm_id} dismissed ({updated['purpose']}).",
            ip_address=_client_ip(request),
        )
        return {"status": "dismissed", "alarm": alarm_to_dict(updated, get_active_persona(db, user.id))}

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
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _reject_agent_context(request, db, user, "test an integration")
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
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # Phase 13: a read is an external action — refused while
        # locked, and an agent context needs the "integrations"
        # permission. Audited.
        _agent_permission(request, db, user, "integrations", f"read from {name}")
        if not (req.action or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide an 'action' (a read-only workflow).",
            )
        try:
            result = integration_service.execute_read(name, req.action.strip(), req.params)
        except Exception as exc:
            raise _integration_error_to_http(exc) from exc
        write_audit_log(
            db,
            "integration.read",
            user_id=user.id,
            detail=f"Integration {name}: read workflow {req.action.strip()} executed.",
            ip_address=_client_ip(request),
        )
        return result

    @app.post("/api/integrations/{name}/draft")
    def draft_integration_route(
        name: str,
        req: IntegrationDraftRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # Phase 13: drafting a send/publish needs the agent's
        # "integrations" permission when an agent context acts.
        _agent_permission(request, db, user, "integrations", f"draft for {name}")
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
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # Phase 13: confirming (executing) a draft needs the agent's
        # "integrations" permission when an agent context acts.
        _agent_permission(request, db, user, "integrations", f"confirm for {name}")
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

    # --- Security + Master Lock (Phase 13, plan §12) ------------------
    # Owner-only, every one of them. An agent context (X-Agent-Name
    # header) is refused on ALL of these with 403 + an audit row —
    # agents must never change their own permissions or disable the
    # owner's security controls. There is no API path by which an
    # agent context can reach a permission change, a lock/unlock, a
    # backup restore, or the audit trail.
    #
    # While the Master Lock is on, the only security mutations allowed
    # are emergency-stop (re-assert) and unlock; permission changes,
    # restores and biometric enrolment refuse with 423.

    def _security_agent_guard(request: Request, db: SASession, user: User) -> None:
        _reject_agent_context(request, db, user, "use the Security controls")

    def _allowed_origins() -> list[str]:
        return [
            origin.strip()
            for origin in settings.webauthn_allowed_origins.split(",")
            if origin.strip()
        ]

    @app.get("/api/security/status")
    def security_status_route(
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        _security_agent_guard(request, db, user)
        state = lock_state(db, user.id)
        return {
            **state,
            "emergency_stop_available": True,
            "agents": 7,
        }

    @app.post("/api/security/emergency-stop")
    def emergency_stop_route(
        req: ConfirmActionRequest,
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        # The one action that must work even while locked (re-assert).
        _security_agent_guard(request, db, user)
        if req.confirm is not True:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Emergency stop requires explicit confirmation: pass confirm=true.",
            )
        open_before = [
            state["agent"]
            for state in workspace_manager.list_workspaces()
            if state.get("status") != "closed"
        ]
        # Stop every agent session first, then engage the lock — the
        # lock is what stops new work from starting afterwards.
        # Phase 5 (v3 §5, supplement §4): the stop also halts all
        # seven agents themselves (persisted lifecycle state). They
        # stay stopped after unlock until the owner starts them again
        # — a restart or an unlock never silently restarts them.
        workspace_manager.close_all()
        stopped_agents = stop_all_agents(
            db, user.id, by=user.username, ip_address=_client_ip(request)
        )
        state = lock_app(db, user.id, locked_by=user.username, ip_address=_client_ip(request))
        return {
            "locked": True,
            "locked_at": state["locked_at"],
            "locked_by": state["locked_by"],
            "workspaces_closed": open_before,
            "workspaces_closed_count": len(open_before),
            "agents_stopped": stopped_agents,
            "agents_stopped_count": len(stopped_agents),
            "message": (
                "Master Lock engaged: all agent sessions stopped, all "
                "agents halted, all workspaces closed, mutating APIs locked."
            ),
        }

    @app.post("/api/security/unlock")
    def unlock_route(
        req: ConfirmActionRequest,
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        _security_agent_guard(request, db, user)
        if req.confirm is not True:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unlock requires explicit confirmation: pass confirm=true.",
            )
        if not is_locked(db, user.id):
            return {**lock_state(db, user.id), "message": "The app was not locked."}
        state = unlock_app(db, user.id, unlocked_by=user.username, ip_address=_client_ip(request))
        return {**state, "message": "Master Lock released: service restored."}

    @app.get("/api/security/audit")
    def security_audit_route(
        request: Request,
        event: str | None = None,
        user_id: int | None = None,
        limit: int = 50,
        offset: int = 0,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        _security_agent_guard(request, db, user)
        limit = max(1, min(limit, 200))
        offset = max(0, offset)
        query = db.query(AuditLog)
        if event:
            query = query.filter(AuditLog.event == event.strip())
        if user_id is not None:
            query = query.filter(AuditLog.user_id == user_id)
        total = query.count()
        rows = (
            query.order_by(AuditLog.id.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return {
            "events": [
                {
                    "id": row.id,
                    "event": row.event,
                    "detail": row.detail or "",
                    "user_id": row.user_id,
                    "ip_address": row.ip_address,
                    "created_at": _iso(row.created_at),
                }
                for row in rows
            ],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @app.get("/api/security/agents")
    def security_agents_route(
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        _security_agent_guard(request, db, user)
        permissions = get_permissions(db, user.id)
        return {
            "agents": [
                {"name": agent, "permissions": permissions[agent]}
                for agent in permissions
            ],
            "definitions": {
                perm: {"label": PERMISSION_LABELS[perm], "description": PERMISSION_DESCRIPTIONS[perm]}
                for perm in PERMISSIONS
            },
        }

    @app.get("/api/security/agents/{agent}/permissions")
    def security_agent_permissions_route(
        agent: str,
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        _security_agent_guard(request, db, user)
        try:
            permissions = get_agent_permissions(db, user.id, agent)
        except PermissionValidationError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return {
            "agent": agent.strip().upper(),
            "permissions": permissions,
            "definitions": {
                perm: {"label": PERMISSION_LABELS[perm], "description": PERMISSION_DESCRIPTIONS[perm]}
                for perm in PERMISSIONS
            },
        }

    @app.post("/api/security/agents/{agent}/permissions")
    def security_set_agent_permissions_route(
        agent: str,
        req: AgentPermissionsRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _security_agent_guard(request, db, user)
        if req.confirm is not True:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Changing agent permissions requires explicit confirmation: pass confirm=true.",
            )
        try:
            permissions = set_agent_permissions(
                db, user.id, agent, req.permissions, ip_address=_client_ip(request)
            )
        except PermissionValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        return {"agent": agent.strip().upper(), "permissions": permissions}

    @app.get("/api/security/backup")
    def security_backup_route(
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        # Reading a backup is allowed while locked — the owner may need
        # it precisely when the app is stopped. The download itself is
        # audited (supplement §7: logs hold the real events).
        _security_agent_guard(request, db, user)
        envelope = build_full_backup(
            db, user.id, integrations=integration_service.list_integrations()
        )
        write_audit_log(
            db,
            "security.backup_created",
            user_id=user.id,
            detail=f"Full backup downloaded (id {envelope.get('id')}).",
            ip_address=_client_ip(request),
        )
        return envelope

    @app.post("/api/security/restore")
    def security_restore_route(
        req: SecurityRestoreRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        # A restore is a destructive mutation: refused while locked
        # (unlock first), and it needs confirm=true + the backup's id.
        _security_agent_guard(request, db, user)
        if req.backup is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Restore body must include 'backup' (a full-backup envelope).",
            )
        try:
            return restore_full_backup(
                db,
                user.id,
                req.backup,
                mode=req.mode,
                confirm=req.confirm,
                backup_id=req.backup_id,
            )
        except BackupValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc

    @app.get("/api/security/biometrics")
    def biometrics_status_route(
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        _security_agent_guard(request, db, user)
        rows = (
            db.query(WebAuthnCredential)
            .filter(WebAuthnCredential.user_id == user.id)
            .order_by(WebAuthnCredential.id)
            .all()
        )
        return {
            "rp_id": settings.webauthn_rp_id,
            "enrolled": [
                {
                    "credential_id": row.credential_id,
                    "name": row.name,
                    "sign_count": row.sign_count,
                    "created_at": _iso(row.created_at),
                }
                for row in rows
            ],
            "enrolled_count": len(rows),
            # Whether a platform authenticator EXISTS can only be
            # probed in the browser — the dashboard asks
            # PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable()
            # and shows the real answer. This server never guesses.
            "platform_authenticator": "not-checked",
            "note": (
                "Biometrics are an optional second factor after the "
                "password login. No biometric data ever reaches this "
                "server; the authenticator keeps it and only proves "
                "possession of the enrolled key."
            ),
        }

    @app.post("/api/security/biometrics/register/begin")
    def biometrics_register_begin_route(
        req: BiometricRegisterBeginRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _security_agent_guard(request, db, user)
        existing = [
            row.credential_id
            for row in db.query(WebAuthnCredential)
            .filter(WebAuthnCredential.user_id == user.id)
            .all()
        ]
        challenge = webauthn_challenges.issue(user.id, "register")
        return registration_options(
            user.id,
            user.username,
            user.display_name,
            settings.webauthn_rp_id,
            challenge,
            existing,
        )

    @app.post("/api/security/biometrics/register/complete")
    def biometrics_register_complete_route(
        req: BiometricRegisterCompleteRequest,
        request: Request,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _security_agent_guard(request, db, user)
        if not isinstance(req.credential, dict) or not req.credential:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide the 'credential' object from navigator.credentials.create().",
            )
        try:
            response = req.credential.get("response") or {}
            client_data_raw = b64url_decode(response.get("clientDataJSON", ""))
            import json as _json

            client_data = _json.loads(client_data_raw.decode("utf-8"))
            challenge = client_data.get("challenge", "")
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Credential response is not valid WebAuthn data.",
            ) from exc
        if not webauthn_challenges.consume(user.id, "register", challenge):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Challenge is unknown or expired — start registration again.",
            )
        try:
            verified = verify_registration(
                req.credential,
                rp_id=settings.webauthn_rp_id,
                allowed_origins=_allowed_origins(),
                expected_challenge=challenge,
            )
        except WebAuthnError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        existing = (
            db.query(WebAuthnCredential)
            .filter(WebAuthnCredential.credential_id == verified["credential_id"])
            .first()
        )
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This authenticator is already enrolled.",
            )
        row = WebAuthnCredential(
            user_id=user.id,
            credential_id=verified["credential_id"],
            public_key=verified["public_key"],
            sign_count=verified["sign_count"],
            name=(req.name or verified["name"]).strip()[:128] or verified["name"],
        )
        db.add(row)
        db.commit()
        write_audit_log(
            db,
            AUDIT_BIOMETRIC_ENROLLED,
            user_id=user.id,
            detail=f"Biometric credential enrolled ({row.name}).",
            ip_address=_client_ip(request),
        )
        return {"enrolled": True, "credential_id": row.credential_id, "name": row.name}

    @app.post("/api/security/biometrics/authenticate/begin")
    def biometrics_authenticate_begin_route(
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        _security_agent_guard(request, db, user)
        rows = (
            db.query(WebAuthnCredential)
            .filter(WebAuthnCredential.user_id == user.id)
            .all()
        )
        if not rows:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No biometric credential is enrolled yet.",
            )
        challenge = webauthn_challenges.issue(user.id, "authenticate")
        return authentication_options(
            challenge,
            [row.credential_id for row in rows],
            settings.webauthn_rp_id,
        )

    @app.post("/api/security/biometrics/authenticate/complete")
    def biometrics_authenticate_complete_route(
        req: BiometricAuthenticateCompleteRequest,
        request: Request,
        user: User = Depends(_current_owner),
        db: SASession = Depends(get_db),
    ):
        _security_agent_guard(request, db, user)
        if not isinstance(req.assertion, dict) or not req.assertion:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide the 'assertion' object from navigator.credentials.get().",
            )
        try:
            response = req.assertion.get("response") or {}
            client_data_raw = b64url_decode(response.get("clientDataJSON", ""))
            import json as _json

            client_data = _json.loads(client_data_raw.decode("utf-8"))
            challenge = client_data.get("challenge", "")
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Assertion response is not valid WebAuthn data.",
            ) from exc
        if not webauthn_challenges.consume(user.id, "authenticate", challenge):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Challenge is unknown or expired — start authentication again.",
            )
        credential_id = (req.assertion.get("id") or "").strip()
        row = (
            db.query(WebAuthnCredential)
            .filter(
                WebAuthnCredential.user_id == user.id,
                WebAuthnCredential.credential_id == credential_id,
            )
            .first()
        )
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unknown credential — it is not enrolled for this owner.",
            )
        try:
            new_count = verify_assertion(
                req.assertion,
                rp_id=settings.webauthn_rp_id,
                allowed_origins=_allowed_origins(),
                expected_challenge=challenge,
                credential_row=row,
            )
        except WebAuthnError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        row.sign_count = new_count
        db.commit()
        write_audit_log(
            db,
            AUDIT_BIOMETRIC_VERIFIED,
            user_id=user.id,
            detail=f"Biometric second factor verified ({row.name}).",
            ip_address=_client_ip(request),
        )
        return {"verified": True, "credential_id": row.credential_id, "name": row.name}

    @app.delete("/api/security/biometrics/{credential_id}")
    def biometrics_delete_route(
        credential_id: str,
        request: Request,
        confirm: bool = False,
        user: User = Depends(_mutating_owner),
        db: SASession = Depends(get_db),
    ):
        _security_agent_guard(request, db, user)
        if confirm is not True:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Removing a biometric credential requires explicit confirmation: pass ?confirm=true.",
            )
        row = (
            db.query(WebAuthnCredential)
            .filter(
                WebAuthnCredential.user_id == user.id,
                WebAuthnCredential.credential_id == credential_id,
            )
            .first()
        )
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Unknown credential.",
            )
        name = row.name
        db.delete(row)
        db.commit()
        write_audit_log(
            db,
            AUDIT_BIOMETRIC_REMOVED,
            user_id=user.id,
            detail=f"Biometric credential removed ({name}).",
            ip_address=_client_ip(request),
        )
        return {"deleted": credential_id, "name": name}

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
                "security_master_lock": SystemFeatureResponse(
                    available=True,
                    phase=13,
                    note="Security + Master Lock: per-agent permissions, full audit trail, encrypted full-app backup/restore, global emergency stop, optional WebAuthn biometric second factor. Agents can never change their own permissions or disable security controls.",
                ),
            },
            locked=is_locked(db, user.id),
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

    # Phase 3 (Master Plan 2 v3, reordered phase 3: web app + PWA,
    # Chromebook-first). The PWA manifest, the service worker and its
    # icons, as explicit file routes — same pattern as above, still no
    # StaticFiles mount. sw.js is served from the root so its scope
    # covers the whole app (a worker under /vendor/ could not).
    @app.get("/manifest.webmanifest", include_in_schema=False)
    def dashboard_manifest():
        return FileResponse(
            os.path.join(_frontend_dir, "manifest.webmanifest"),
            media_type="application/manifest+json",
        )

    @app.get("/sw.js", include_in_schema=False)
    def dashboard_service_worker():
        return FileResponse(
            os.path.join(_frontend_dir, "sw.js"),
            media_type="application/javascript",
        )

    @app.get("/icons/icon-192.png", include_in_schema=False)
    def dashboard_icon_192():
        return FileResponse(
            os.path.join(_frontend_dir, "icons", "icon-192.png"),
            media_type="image/png",
        )

    @app.get("/icons/icon-512.png", include_in_schema=False)
    def dashboard_icon_512():
        return FileResponse(
            os.path.join(_frontend_dir, "icons", "icon-512.png"),
            media_type="image/png",
        )

    return app


app = create_app()
