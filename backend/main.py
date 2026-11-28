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
from database.models import User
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
        version="0.2.0",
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

    return app


app = create_app()
