"""Owner authentication for UNIQUE AI (Master Plan 1, Phase 2, plan §12).

- Owner registration + login (first registered user becomes the owner).
- Strong password policy: minimum 8 characters, at least one letter and
  one digit.
- Passwords hashed with argon2id (see ``security/hashing.py``).
- Login issues a secure random session token with expiry; only the token
  hash is stored. Logout revokes the session.
- Every auth event writes an audit-log entry (login success/failure,
  registration, logout). Failed logins never reveal whether the username
  or the password was wrong.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session as SASession

from config.settings import Settings, get_settings
from database.models import Session as DbSession, User
from security.audit import write_audit_log
from security.hashing import hash_password, verify_password
from security.tokens import expiry_datetime, generate_token, hash_token, is_expired

MIN_PASSWORD_LENGTH = 8

# Audit event names (stable strings — also used by tests).
EVENT_REGISTER = "auth.register"
EVENT_LOGIN_SUCCESS = "auth.login_success"
EVENT_LOGIN_FAILURE = "auth.login_failure"
EVENT_LOGOUT = "auth.logout"


class AuthError(ValueError):
    """An authentication/registration failure (message is safe to show)."""


def validate_password(password: str) -> None:
    """Enforce the password policy. Raises AuthError on violation."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AuthError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.")
    if not any(c.isalpha() for c in password):
        raise AuthError("Password must contain at least one letter.")
    if not any(c.isdigit() for c in password):
        raise AuthError("Password must contain at least one digit.")


def register_user(
    db: SASession,
    username: str,
    password: str,
    display_name: str = "",
    ip_address: str | None = None,
) -> User:
    """Register a new user. The first user ever registered becomes the owner."""
    username = username.strip()
    if not username:
        raise AuthError("Username must not be empty.")
    if len(username) > 64:
        raise AuthError("Username must be at most 64 characters long.")
    validate_password(password)

    existing = db.query(User).filter(User.username == username).first()
    if existing is not None:
        raise AuthError("Username is already taken.")

    is_owner = db.query(User).count() == 0  # first account = owner (Master Lock)
    user = User(
        username=username,
        display_name=display_name or username,
        password_hash=hash_password(password),
        is_owner=is_owner,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    write_audit_log(
        db,
        EVENT_REGISTER,
        user_id=user.id,
        detail=f"User '{username}' registered (owner={is_owner}).",
        ip_address=ip_address,
    )
    return user


def login(
    db: SASession,
    username: str,
    password: str,
    settings: Settings | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    device_id: str | None = None,
    device_name: str | None = None,
) -> tuple[User, str]:
    """Verify credentials and create a session. Returns (user, raw token).

    On failure raises AuthError with a generic message (no user enumeration)
    and writes an audit entry. The raw token is returned once — only its
    hash is stored.

    Phase 2 (Master Plan 2 v3, cloud base): ``device_id`` /
    ``device_name`` tag the session with its device, so the owner can
    list devices and revoke one device at a time (see
    ``security/devices.py``). They are identifiers, not secrets.
    """
    settings = settings or get_settings()
    user = db.query(User).filter(User.username == username.strip()).first()
    if user is None or not user.is_active or not verify_password(password, user.password_hash):
        write_audit_log(
            db,
            EVENT_LOGIN_FAILURE,
            user_id=user.id if user else None,
            detail=f"Failed login attempt for username '{username.strip()}'.",
            ip_address=ip_address,
        )
        raise AuthError("Invalid username or password.")

    token = generate_token()
    session = DbSession(
        user_id=user.id,
        token_hash=hash_token(token),
        expires_at=expiry_datetime(settings.session_expiry_hours),
        ip_address=ip_address,
        user_agent=user_agent,
        device_id=(device_id or "")[:128] or None,
        device_name=(device_name or "")[:128] or None,
        last_seen_at=datetime.now(timezone.utc),
    )
    user.last_login_at = datetime.now(timezone.utc)
    db.add(session)
    db.commit()
    write_audit_log(
        db,
        EVENT_LOGIN_SUCCESS,
        user_id=user.id,
        detail=f"User '{user.username}' logged in.",
        ip_address=ip_address,
    )
    return user, token


def get_user_from_token(db: SASession, token: str) -> User | None:
    """Resolve a bearer token to its user, or None if invalid/expired/revoked."""
    if not token:
        return None
    session = db.query(DbSession).filter(DbSession.token_hash == hash_token(token)).first()
    if session is None or session.revoked_at is not None:
        return None
    if is_expired(session.expires_at):
        return None
    user = db.query(User).filter(User.id == session.user_id).first()
    if user is None or not user.is_active:
        return None
    return user


def logout(db: SASession, token: str, ip_address: str | None = None) -> bool:
    """Revoke the session for a token. Returns True if a session was revoked."""
    if not token:
        return False
    session = db.query(DbSession).filter(DbSession.token_hash == hash_token(token)).first()
    if session is None or session.revoked_at is not None:
        return False
    session.revoked_at = datetime.now(timezone.utc)
    db.commit()
    write_audit_log(
        db,
        EVENT_LOGOUT,
        user_id=session.user_id,
        detail="User logged out (session revoked).",
        ip_address=ip_address,
    )
    return True
