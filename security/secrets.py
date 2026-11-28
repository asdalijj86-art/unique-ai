"""Encrypted secrets storage for UNIQUE AI (Master Plan 1, Phase 2, §12).

API keys and other secrets are encrypted with **Fernet** (AES-128-CBC +
HMAC-SHA256, authenticated encryption) from the ``cryptography`` library.
The Fernet key comes ONLY from the environment variable
``UNIQUE_AI_SECRET_KEY`` — it is never hardcoded, never committed, and
never written to a file by this code.

Generate a key:
    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

Then put it in ``.env`` (gitignored) as ``UNIQUE_AI_SECRET_KEY=<key>``.
Without the key, encryption/decryption raise ``SecretKeyMissingError`` —
the application fails loudly instead of silently storing secrets in
plaintext.
"""

from __future__ import annotations

import os

from cryptography.fernet import Fernet, InvalidToken

ENV_VAR = "UNIQUE_AI_SECRET_KEY"


class SecretKeyMissingError(RuntimeError):
    """Raised when no UNIQUE_AI_SECRET_KEY is configured."""


def _get_fernet() -> Fernet:
    key = os.environ.get(ENV_VAR, "")
    if not key:
        raise SecretKeyMissingError(
            f"{ENV_VAR} is not set. Generate a key with "
            "`python -c \"from cryptography.fernet import Fernet; "
            "print(Fernet.generate_key().decode())\"` and put it in .env."
        )
    try:
        return Fernet(key.encode("utf-8"))
    except Exception as exc:  # invalid base64 / wrong length
        raise SecretKeyMissingError(f"{ENV_VAR} is not a valid Fernet key: {exc}") from exc


def generate_key() -> str:
    """Generate a fresh Fernet key (for setup scripts / docs)."""
    return Fernet.generate_key().decode("utf-8")


def encrypt_secret(plaintext: str) -> str:
    """Encrypt a secret (e.g. an API key). Returns a Fernet token string."""
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(token: str) -> str:
    """Decrypt a Fernet token. Raises ValueError on a bad/tampered token."""
    try:
        return _get_fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Could not decrypt secret: invalid token or wrong key.") from exc
