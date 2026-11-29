"""AES-256-GCM encryption for long-term memory (Master Plan 1 security
audit fix, Defect 1).

Split of duties (see ``documentation/security.md``):

- **Memory** (``memories.content``) — AES-256-GCM, this module.
- **API keys / secrets** — Fernet, ``security/secrets.py`` (unchanged).
  Fernet secrets are NOT converted; that would need a separate formal
  migration.

Format (versioned, so a future algorithm change can migrate)::

    mem-v1:<base64url nonce, 12 bytes>:<base64url ciphertext+auth tag>

- A fresh unique secure-random 12-byte nonce is generated for EVERY
  encryption and never reused (two identical plaintexts therefore
  produce different ciphertexts).
- Authentication is AES-GCM itself: any tampering with the ciphertext
  or the auth tag makes decryption fail (``InvalidTag``).
- An unknown version prefix is rejected safely — never decrypted as
  if it were a known format.

Key management
--------------
- The master key NEVER lives in the database. It comes ONLY from the
  environment variable ``UNIQUE_AI_MEMORY_KEY`` — a base64-encoded
  32-byte key (AES-256). Generate one with::

      python -c "from security.memory_encryption import generate_memory_key; print(generate_memory_key())"

  and put it in ``.env`` (gitignored) as ``UNIQUE_AI_MEMORY_KEY=<key>``.
- The key is never committed to git, never written to a file by this
  code, never put in logs, error messages or API responses.
- NO silent fallback to plaintext: when the key is missing or invalid,
  encryption raises ``MemoryKeyMissingError`` and decryption of an
  encrypted value raises ``MemoryEncryptionError``. Writes fail loudly
  instead of storing plaintext; reads of encrypted rows fail loudly
  instead of showing empty data.
- Rotation: ``UNIQUE_AI_MEMORY_PREVIOUS_KEY`` (optional, same format)
  is tried as a decryption fallback, so a key change does not lose
  data — read with the old key, re-encrypt with the new one (see
  ``memory/migration.py: rekey_memories``). Lost key: without the key,
  encrypted memory CANNOT be recovered — restore from the
  pre-migration backup (see ``documentation/security.md``).
- Legacy plaintext rows (written before this fix) are NOT encrypted
  values and are recognised by ``is_encrypted()`` returning False;
  the model layer passes them through readable until the migration
  encrypts them. That is the partially-migrated state, by design.
"""

from __future__ import annotations

import base64
import binascii
import os
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ENV_VAR = "UNIQUE_AI_MEMORY_KEY"
PREVIOUS_ENV_VAR = "UNIQUE_AI_MEMORY_PREVIOUS_KEY"

CURRENT_VERSION = "v1"
PREFIX = "mem-v1:"
_NONCE_BYTES = 12
_KEY_BYTES = 32


class MemoryKeyMissingError(RuntimeError):
    """Raised when no usable UNIQUE_AI_MEMORY_KEY is configured."""


class MemoryEncryptionError(ValueError):
    """Raised when a memory value cannot be encrypted/decrypted.

    The message never contains memory content or any key material.
    """


def generate_memory_key() -> str:
    """Generate a fresh base64-encoded 32-byte AES-256 key."""
    return base64.urlsafe_b64encode(secrets.token_bytes(_KEY_BYTES)).decode("utf-8")


def _parse_key(raw: str, env_var: str) -> bytes:
    """Decode one base64 key; raises MemoryKeyMissingError on any problem."""
    try:
        key = base64.urlsafe_b64decode(raw.encode("utf-8"))
    except (binascii.Error, ValueError) as exc:
        raise MemoryKeyMissingError(
            f"{env_var} is not a valid base64-encoded key."
        ) from exc
    if len(key) != _KEY_BYTES:
        raise MemoryKeyMissingError(
            f"{env_var} must decode to exactly 32 bytes (AES-256)."
        )
    return key


def _current_key() -> bytes:
    raw = os.environ.get(ENV_VAR, "")
    if not raw:
        raise MemoryKeyMissingError(
            f"{ENV_VAR} is not set. Generate a key with "
            "`python -c \"from security.memory_encryption import "
            "generate_memory_key; print(generate_memory_key())\"` "
            "and put it in .env."
        )
    return _parse_key(raw, ENV_VAR)


def _candidate_keys() -> list[bytes]:
    """Current key first, then the previous (rotation) key if set."""
    keys = [_current_key()]
    previous = os.environ.get(PREVIOUS_ENV_VAR, "")
    if previous:
        keys.append(_parse_key(previous, PREVIOUS_ENV_VAR))
    return keys


def is_encrypted(value: str | None) -> bool:
    """True when ``value`` is a versioned memory ciphertext."""
    return isinstance(value, str) and value.startswith(PREFIX)


def get_encryption_version(value: str | None) -> str | None:
    """The encryption version of a ciphertext (``"v1"``), else None."""
    if not isinstance(value, str):
        return None
    if value.startswith(PREFIX):
        return CURRENT_VERSION
    if value.startswith("mem-"):
        # A versioned format we do not know — report it, never guess.
        return value.split(":", 1)[0][len("mem-"):] or None
    return None


def encrypt_memory(plaintext: str, *, key: bytes | None = None) -> str:
    """Encrypt one memory content string. Returns the versioned
    ``mem-v1:<nonce>:<ciphertext+tag>`` token."""
    if not isinstance(plaintext, str):
        raise MemoryEncryptionError("Memory content must be a string.")
    aes_key = key if key is not None else _current_key()
    nonce = secrets.token_bytes(_NONCE_BYTES)
    ciphertext = AESGCM(aes_key).encrypt(nonce, plaintext.encode("utf-8"), None)
    return (
        PREFIX
        + base64.urlsafe_b64encode(nonce).decode("utf-8")
        + ":"
        + base64.urlsafe_b64encode(ciphertext).decode("utf-8")
    )


def decrypt_memory(value: str, *, key: bytes | None = None) -> str:
    """Decrypt a versioned memory ciphertext back to plaintext.

    Raises ``MemoryEncryptionError`` on an unknown version, malformed
    token, tampered ciphertext/auth tag, or a wrong key. A value that
    is not a ciphertext at all is NOT silently returned — legacy
    plaintext passthrough lives in the model layer
    (``database/models.py``), which is the only place that may
    distinguish "not yet migrated" from "encrypted".
    """
    if not isinstance(value, str) or not value.startswith(PREFIX):
        if isinstance(value, str) and value.startswith("mem-"):
            raise MemoryEncryptionError(
                "Unknown memory encryption version — refusing to decrypt."
            )
        raise MemoryEncryptionError("Value is not an encrypted memory record.")
    parts = value.split(":")
    if len(parts) != 3:
        raise MemoryEncryptionError("Malformed encrypted memory record.")
    try:
        nonce = base64.urlsafe_b64decode(parts[1].encode("utf-8"))
        ciphertext = base64.urlsafe_b64decode(parts[2].encode("utf-8"))
    except (binascii.Error, ValueError) as exc:
        raise MemoryEncryptionError("Malformed encrypted memory record.") from exc
    if len(nonce) != _NONCE_BYTES:
        raise MemoryEncryptionError("Malformed encrypted memory record.")
    keys = [key] if key is not None else _candidate_keys()
    last_error: Exception | None = None
    for candidate in keys:
        try:
            return AESGCM(candidate).decrypt(nonce, ciphertext, None).decode("utf-8")
        except (InvalidTag, ValueError, UnicodeDecodeError) as exc:
            last_error = exc
            continue
    raise MemoryEncryptionError(
        "Could not decrypt memory: tampered data or wrong key."
    ) from last_error


def unwrap_memory_error(exc: BaseException) -> BaseException | None:
    """Walk an exception chain for a memory key/encryption error.

    SQLAlchemy wraps ``process_bind_param`` failures in
    ``sqlalchemy.exc.StatementError``, so a missing key on WRITE
    surfaces as a StatementError whose cause is the real
    ``MemoryKeyMissingError``. Callers that must fail with the clean
    error (the service layer, the API error handler) unwrap with this
    instead of reporting the wrapper.
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (MemoryKeyMissingError, MemoryEncryptionError)):
            return current
        current = current.__cause__ or current.__context__
    return None
    """Decrypt with an explicit key list (used by key rotation)."""
    if not keys:
        raise MemoryEncryptionError("No decryption key supplied.")
    last_error: Exception | None = None
    for candidate in keys:
        try:
            return decrypt_memory(value, key=candidate)
        except MemoryEncryptionError as exc:
            last_error = exc
            continue
    raise MemoryEncryptionError(
        "Could not decrypt memory with any supplied key."
    ) from last_error
