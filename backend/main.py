"""UNIQUE AI FastAPI backend (Master Plan 1, Phase 2, plan §13/§14).

Endpoints (Phase 2 scope):
- GET  /health — liveness check (also verifies the database is reachable)
- POST /api/auth/register — owner/user registration
- POST /api/auth/login — login, returns a bearer session token
- POST /api/auth/logout — revoke the current session
- GET  /api/auth/me — the authenticated user's profile

Later phases add the Core Brain, personas, agents, memory, voice, map and
integration routes to this same app.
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
    persona: str = Field(default="unica", max_length=16)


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
        version="0.3.0",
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
        persona = req.persona.lower()
        if persona not in ("unique", "unica"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="persona must be 'unique' or 'unica'.",
            )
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
