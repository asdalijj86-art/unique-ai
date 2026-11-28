"""Unit + API tests for UNIQUE AI authentication (Master Plan 1, Phase 2).

Covers: registration, login success, wrong password rejected, session
expiry, logout, weak-password policy, duplicate registration, and audit
log entries for auth events — at both the service layer and the HTTP API.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from database.models import AuditLog, Session as DbSession, User
from security.auth import (
    EVENT_LOGIN_FAILURE,
    EVENT_LOGIN_SUCCESS,
    EVENT_LOGOUT,
    EVENT_REGISTER,
    AuthError,
    get_user_from_token,
    login,
    logout,
    register_user,
)
from security.secrets import decrypt_secret, encrypt_secret
from security.tokens import hash_token


# --- Service-layer tests -------------------------------------------------

def test_register_and_login_success(db_session, settings):
    user = register_user(db_session, "owner", "Password123")
    assert user.is_owner is True
    logged_in, token = login(db_session, "owner", "Password123", settings=settings)
    assert logged_in.id == user.id
    assert token
    assert get_user_from_token(db_session, token) is not None
    assert get_user_from_token(db_session, token).username == "owner"


def test_register_weak_password_rejected(db_session):
    for bad in ("short", "12345678", "password", "PASSWORD"):
        try:
            register_user(db_session, f"u_{bad}", bad)
        except AuthError:
            continue
        raise AssertionError(f"weak password accepted: {bad!r}")
    assert db_session.query(User).count() == 0


def test_register_duplicate_username_rejected(db_session):
    register_user(db_session, "owner", "Password123")
    try:
        register_user(db_session, "owner", "OtherPass123")
    except AuthError as exc:
        assert "already taken" in str(exc)
    else:
        raise AssertionError("duplicate username was accepted")


def test_login_wrong_password_rejected(db_session, settings):
    register_user(db_session, "owner", "Password123")
    try:
        login(db_session, "owner", "WrongPass123", settings=settings)
    except AuthError as exc:
        assert "Invalid username or password" in str(exc)
    else:
        raise AssertionError("wrong password was accepted")


def test_login_unknown_user_rejected(db_session, settings):
    try:
        login(db_session, "nobody", "Password123", settings=settings)
    except AuthError as exc:
        assert "Invalid username or password" in str(exc)
    else:
        raise AssertionError("unknown user was accepted")


def test_session_expiry(db_session, settings):
    register_user(db_session, "owner", "Password123")
    _, token = login(db_session, "owner", "Password123", settings=settings)
    assert get_user_from_token(db_session, token) is not None
    # Move the session's expiry into the past.
    row = db_session.query(DbSession).filter(DbSession.token_hash == hash_token(token)).first()
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()
    assert get_user_from_token(db_session, token) is None


def test_logout_revokes_session(db_session, settings):
    register_user(db_session, "owner", "Password123")
    _, token = login(db_session, "owner", "Password123", settings=settings)
    assert logout(db_session, token) is True
    assert get_user_from_token(db_session, token) is None
    assert logout(db_session, token) is False  # already revoked


def test_audit_log_written_for_auth_events(db_session, settings):
    register_user(db_session, "owner", "Password123")
    try:
        login(db_session, "owner", "WrongPass123", settings=settings)
    except AuthError:
        pass
    login(db_session, "owner", "Password123", settings=settings)
    events = [row.event for row in db_session.query(AuditLog).order_by(AuditLog.id).all()]
    assert events == [EVENT_REGISTER, EVENT_LOGIN_FAILURE, EVENT_LOGIN_SUCCESS]
    # Logout also writes an entry.
    _, token = login(db_session, "owner", "Password123", settings=settings)
    logout(db_session, token)
    events = [row.event for row in db_session.query(AuditLog).order_by(AuditLog.id).all()]
    assert events[-1] == EVENT_LOGOUT


def test_encrypted_secrets_roundtrip():
    secret = "sk-test-gemini-key-123"
    token = encrypt_secret(secret)
    assert token != secret
    assert decrypt_secret(token) == secret


# --- HTTP API tests ------------------------------------------------------

def test_api_register_login_me_logout_flow(client):
    r = client.post("/api/auth/register", json={
        "username": "owner", "password": "Password123", "display_name": "Owner"})
    assert r.status_code == 201, r.text
    assert r.json()["is_owner"] is True

    r = client.post("/api/auth/login", json={"username": "owner", "password": "Password123"})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    assert r.json()["user"]["username"] == "owner"

    r = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert r.json()["username"] == "owner"

    r = client.post("/api/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert r.json()["logged_out"] is True

    # Token no longer works after logout.
    r = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_api_login_wrong_password_401(client):
    client.post("/api/auth/register", json={"username": "owner", "password": "Password123"})
    r = client.post("/api/auth/login", json={"username": "owner", "password": "WrongPass123"})
    assert r.status_code == 401


def test_api_register_weak_password_400(client):
    r = client.post("/api/auth/register", json={"username": "owner", "password": "short"})
    assert r.status_code == 400


def test_api_register_duplicate_400(client):
    client.post("/api/auth/register", json={"username": "owner", "password": "Password123"})
    r = client.post("/api/auth/register", json={"username": "owner", "password": "OtherPass123"})
    assert r.status_code == 400


def test_api_me_without_token_401(client):
    r = client.get("/api/auth/me")
    assert r.status_code == 401


def test_api_health_ok(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["database"] == "ok"
