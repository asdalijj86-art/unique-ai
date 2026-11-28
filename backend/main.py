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

Later phases add the agents, memory, voice, map and integration routes
to this same app.
"""

from __future__ import annotations

import os
import sys

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session as SASession

# Allow running from the repo root without installing the package.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.settings import Settings, get_settings
from core_brain.brain import BrainError, CoreBrain
from core_brain.providers import describe_providers, provider_chain
from database.models import AgentTask, Conversation, ConversationMessage, User
from database.session import get_db, init_db
from personalities import get_persona, is_valid_persona, list_personas
from personalities.service import get_active_persona, set_active_persona
from security.audit import write_audit_log
from security.auth import AuthError, get_user_from_token, login, logout, register_user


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


class BrainSubtaskResponse(BaseModel):
    id: int
    agent_name: str
    title: str
    status: str


class BrainChatResponse(BaseModel):
    conversation_id: int
    answer: str
    intent: str
    provider: str
    persona: str
    plan: dict
    subtasks: list[BrainSubtaskResponse]
    tools_used: list[str]


class ProviderResponse(BaseModel):
    name: str
    model: str
    active: bool
    configured: bool
    vision: bool
    streaming: bool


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


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        init_db(settings)
        yield

    app = FastAPI(
        title="UNIQUE AI",
        description="UNIQUE AI backend — Master Plan 1",
        version="0.4.0",
        lifespan=lifespan,
    )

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
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        # Resolve the conversation FIRST so a bad conversation_id fails
        # before the brain does any work.
        if req.conversation_id is not None:
            conversation = (
                db.query(Conversation)
                .filter(
                    Conversation.id == req.conversation_id,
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
                title=req.message.strip()[:60] or "Conversation",
            )
            db.add(conversation)
            db.flush()
        try:
            brain = CoreBrain(
                providers=provider_chain(settings),
                settings=settings,
                documents_base_dir=repo_root,
            )
            result = brain.chat(req.message, persona=persona, is_owner=user.is_owner)
        except BrainError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc

        # Persist both messages + one agent-task row per plan step
        # (Phase 2 models, plan §9).
        db.add(
            ConversationMessage(
                conversation_id=conversation.id, role="user", content=req.message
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
        )

    return app


app = create_app()
