"""Per-person encrypted API-key store (Master Plan 2 v3, Phase 9 —
v3 §16/§17, supplement §2 "API Keys محفوظ رکھو").

This is the store Phase 8's report recorded as "still not wired
(Phase 9 decision)". It is wired now: integration clients resolve a
per-person key FIRST (see ``integrations/base.py``'s key resolver),
with environment variables only as a documented legacy fallback.

Design (the user's standing security order: per-person login, own
encrypted API key per person, AES-GCM):

- One row per (owner, provider) — ``database.models.ApiKey``.
  ``provider`` is one of the eight integration names or ``gemini``
  (the model provider). Nothing else is accepted.
- Encryption reuses ``security/memory_encryption.py`` (AES-256-GCM,
  key from ``UNIQUE_AI_MEMORY_KEY`` only — the master key never lives
  in the database). No silent fallback to plaintext: when the key is
  missing or invalid, storing fails loudly
  (``MemoryKeyMissingError`` → HTTP 503 at the API layer) instead of
  storing a plaintext key.
- The plaintext key NEVER appears in the database, in a log, or in an
  API response. Listings carry only the masked value (``••••`` + last
  4 characters) and the stored ``key_hint``; listing never decrypts.
- Decryption happens only inside this module, only to hand the key
  to a provider client at call time (``get_api_key_value`` /
  ``resolve_key_for_env``) — the value is never returned to a caller
  over HTTP.
- Every store / rotate / delete is audited (``api_key.stored`` /
  ``api_key.rotated`` / ``api_key.deleted``).
- Master Lock gates mutations at the API layer (``_mutating_owner``,
  HTTP 423) — this module itself does not check the lock, so the
  service layer stays testable without HTTP.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session as SASession

from database.models import ApiKey
from security.audit import write_audit_log
from security.memory_encryption import decrypt_memory, encrypt_memory

# Providers a per-person key may be stored for: the eight named
# integrations (v3 §16, confirmed from Plan 1's record) + the model
# provider (supplement §2). No invented provider is accepted.
KEY_PROVIDERS: tuple[str, ...] = (
    "whatsapp",
    "facebook",
    "instagram",
    "tiktok",
    "youtube",
    "gmail",
    "drive",
    "calendar",
    "gemini",
)

# Environment variable → provider, for key resolution. The
# integration clients read these env vars today; the resolver maps
# each one to the provider whose per-person key replaces it.
# Environment variable → provider, for key resolution. Only
# SECRET-bearing variables are mapped — identifiers are not secrets
# and never come from the key store:
# - ``WHATSAPP_PHONE_NUMBER_ID`` is a phone-number id, not a secret:
#   it stays environment-only.
# - ``YOUTUBE_API_KEY`` is a read-only, non-account-scoped key: it
#   stays environment-only. The stored per-person YouTube key is the
#   OAuth access token (the account-scoped credential).
ENV_VAR_TO_PROVIDER: dict[str, str] = {
    "GEMINI_API_KEY": "gemini",
    "WHATSAPP_ACCESS_TOKEN": "whatsapp",
    "FACEBOOK_ACCESS_TOKEN": "facebook",
    "INSTAGRAM_ACCESS_TOKEN": "instagram",
    "TIKTOK_ACCESS_TOKEN": "tiktok",
    "YOUTUBE_ACCESS_TOKEN": "youtube",
    "GMAIL_ACCESS_TOKEN": "gmail",
    "GOOGLE_DRIVE_ACCESS_TOKEN": "drive",
    "GOOGLE_CALENDAR_ACCESS_TOKEN": "calendar",
}

AUDIT_KEY_STORED = "api_key.stored"
AUDIT_KEY_ROTATED = "api_key.rotated"
AUDIT_KEY_DELETED = "api_key.deleted"


class ApiKeyError(ValueError):
    """A key-store operation failed (message is safe to show)."""


def validate_provider(provider: str) -> str:
    """Normalised provider name, or raises ApiKeyError."""
    name = (provider or "").strip().lower()
    if name not in KEY_PROVIDERS:
        raise ApiKeyError(
            f"Unknown provider {provider!r}. Keys can be stored for: "
            + ", ".join(KEY_PROVIDERS)
            + "."
        )
    return name


def mask_key(value: str) -> str:
    """Masked display for a key: ``••••`` + last 4 characters."""
    if not value:
        return "••••"
    return "••••" + value[-4:]


def _row_dict(row: ApiKey) -> dict:
    """The public shape of a stored key — masked, never the value."""
    return {
        "provider": row.provider,
        "masked": "••••" + (row.key_hint or ""),
        "key_hint": row.key_hint or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "rotated_at": row.rotated_at.isoformat() if row.rotated_at else None,
        "source": "per-person-store",
    }


def list_api_keys(db: SASession, user_id: int) -> list[dict]:
    """All of the owner's stored keys, masked. Never decrypts."""
    rows = (
        db.query(ApiKey)
        .filter(ApiKey.user_id == user_id)
        .order_by(ApiKey.provider)
        .all()
    )
    return [_row_dict(row) for row in rows]


def has_api_key(db: SASession, user_id: int, provider: str) -> bool:
    """True when the owner has a stored key for ``provider``."""
    name = validate_provider(provider)
    return (
        db.query(ApiKey)
        .filter(ApiKey.user_id == user_id, ApiKey.provider == name)
        .first()
        is not None
    )


def get_api_key_value(db: SASession, user_id: int, provider: str) -> str | None:
    """Decrypt and return the owner's stored key for ``provider``.

    Server-side only — callers must pass the value straight to a
    provider client and never put it in a response, a log, or an
    error message. Returns None when no key is stored.
    """
    name = validate_provider(provider)
    row = (
        db.query(ApiKey)
        .filter(ApiKey.user_id == user_id, ApiKey.provider == name)
        .first()
    )
    if row is None:
        return None
    return decrypt_memory(row.encrypted_value)


def resolve_key_for_env(db: SASession, user_id: int, env_var: str) -> str | None:
    """The per-person key that replaces ``env_var``, if one is stored.

    Returns None when the env var maps to no provider, or the owner
    has no stored key for that provider — the caller then falls back
    to the environment variable (the documented legacy path).
    """
    provider = ENV_VAR_TO_PROVIDER.get((env_var or "").strip())
    if provider is None:
        return None
    return get_api_key_value(db, user_id, provider)


def store_api_key(
    db: SASession, user_id: int, provider: str, value: str, *, ip_address: str | None = None
) -> dict:
    """Store (or replace) the owner's key for ``provider``.

    The value is encrypted with AES-256-GCM before it touches the
    database. A missing/invalid master key raises
    ``MemoryKeyMissingError`` — the store fails loudly, never in
    plaintext. Storing a key for a provider that already has one
    REPLACES it (same as rotating, without the ``rotated_at`` stamp —
    use :func:`rotate_api_key` for an explicit rotation).
    """
    name = validate_provider(provider)
    if not isinstance(value, str) or not value.strip():
        raise ApiKeyError("Provide a non-empty API key value.")
    if len(value.strip()) < 8:
        raise ApiKeyError("That API key looks too short to be real (under 8 characters).")
    clean = value.strip()
    encrypted = encrypt_memory(clean)
    row = (
        db.query(ApiKey)
        .filter(ApiKey.user_id == user_id, ApiKey.provider == name)
        .first()
    )
    if row is None:
        row = ApiKey(user_id=user_id, provider=name)
        db.add(row)
    row.encrypted_value = encrypted
    row.key_hint = clean[-4:]
    db.commit()
    db.refresh(row)
    write_audit_log(
        db,
        AUDIT_KEY_STORED,
        user_id=user_id,
        detail=f"API key stored for provider {name!r} (encrypted, masked display only).",
        ip_address=ip_address,
    )
    return _row_dict(row)


def rotate_api_key(
    db: SASession, user_id: int, provider: str, value: str, *, ip_address: str | None = None
) -> dict:
    """Replace the owner's key for ``provider`` and stamp it rotated.

    Refuses when no key is stored yet — rotation replaces an existing
    key; a first key is stored with :func:`store_api_key`.
    """
    name = validate_provider(provider)
    row = (
        db.query(ApiKey)
        .filter(ApiKey.user_id == user_id, ApiKey.provider == name)
        .first()
    )
    if row is None:
        raise ApiKeyError(
            f"No API key is stored for provider {name!r} yet — store one first."
        )
    stored = store_api_key(db, user_id, name, value, ip_address=ip_address)
    row = (
        db.query(ApiKey)
        .filter(ApiKey.user_id == user_id, ApiKey.provider == name)
        .first()
    )
    row.rotated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    write_audit_log(
        db,
        AUDIT_KEY_ROTATED,
        user_id=user_id,
        detail=f"API key rotated for provider {name!r} (encrypted, masked display only).",
        ip_address=ip_address,
    )
    return _row_dict(row)


def delete_api_key(
    db: SASession, user_id: int, provider: str, *, ip_address: str | None = None
) -> bool:
    """Delete the owner's stored key for ``provider``.

    Returns True when a key was deleted, False when none was stored.
    After deletion the integration falls back to the environment
    variable (if set) — deleting a stored key never invents a key.
    """
    name = validate_provider(provider)
    row = (
        db.query(ApiKey)
        .filter(ApiKey.user_id == user_id, ApiKey.provider == name)
        .first()
    )
    if row is None:
        return False
    db.delete(row)
    db.commit()
    write_audit_log(
        db,
        AUDIT_KEY_DELETED,
        user_id=user_id,
        detail=f"API key deleted for provider {name!r}.",
        ip_address=ip_address,
    )
    return True
