"""Session tokens for UNIQUE AI (Master Plan 1, Phase 2, plan §12).

Tokens are 384-bit random values from ``secrets`` (CSPRNG). Only a SHA-256
hash of a token is stored in the database — a leaked database dump cannot
be used to impersonate a session. Tokens expire (default 72 h, see
``UNIQUE_AI_SESSION_HOURS``) and can be revoked on logout.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone


def generate_token() -> str:
    """Generate a new random session token (URL-safe, 384 bits)."""
    return secrets.token_urlsafe(48)


def hash_token(token: str) -> str:
    """SHA-256 hex digest of a token — what is stored in the database."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def expiry_datetime(hours: int) -> datetime:
    """UTC expiry timestamp ``hours`` from now."""
    return datetime.now(timezone.utc) + timedelta(hours=hours)


def is_expired(expires_at: datetime) -> bool:
    now = datetime.now(timezone.utc)
    exp = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=timezone.utc)
    return now >= exp
