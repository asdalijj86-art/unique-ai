"""Password hashing for UNIQUE AI (Master Plan 1, Phase 2, plan §12).

Primary algorithm: **argon2id** via ``argon2-cffi`` — the current
recommended password hash (memory-hard, resistant to GPU cracking).
Fallback: **scrypt** via the standard library ``hashlib`` — used ONLY if
argon2-cffi cannot be imported (e.g. a minimal environment without the
compiled bindings). The stored hash is self-describing
(``$argon2id$...`` or ``$scrypt$...``), so verification always picks the
right algorithm and hashes can be upgraded on next login.

No plaintext password is ever stored or logged.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

try:
    from argon2 import PasswordHasher as _Argon2Hasher
    from argon2.exceptions import VerifyMismatchError

    _HAS_ARGON2 = True
except ImportError:  # pragma: no cover - fallback path
    _HAS_ARGON2 = False

# argon2id parameters (OWASP-recommended baseline for interactive login).
_ARGON2_TIME_COST = 3
_ARGON2_MEMORY_COST_KIB = 65536  # 64 MiB
_ARGON2_PARALLELISM = 4

# scrypt fallback parameters (stdlib hashlib.scrypt).
_SCRYPT_N = 2**15
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 64


def hash_password(password: str) -> str:
    """Hash a password. Returns a self-describing hash string."""
    if _HAS_ARGON2:
        hasher = _Argon2Hasher(
            time_cost=_ARGON2_TIME_COST,
            memory_cost=_ARGON2_MEMORY_COST_KIB,
            parallelism=_ARGON2_PARALLELISM,
        )
        return hasher.hash(password)
    # Fallback: scrypt via hashlib (stdlib only). Format:
    # $scrypt$n=32768$r=8$p=1$salt_hex$hash_hex
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return (
        f"$scrypt$n={_SCRYPT_N}$r={_SCRYPT_R}$p={_SCRYPT_P}"
        f"${salt.hex()}${digest.hex()}"
    )


def verify_password(password: str, password_hash: str) -> bool:
    """Check a password against a stored hash. Constant-time where possible."""
    if password_hash.startswith("$argon2"):
        if not _HAS_ARGON2:
            return False
        hasher = _Argon2Hasher(
            time_cost=_ARGON2_TIME_COST,
            memory_cost=_ARGON2_MEMORY_COST_KIB,
            parallelism=_ARGON2_PARALLELISM,
        )
        try:
            return hasher.verify(password_hash, password)
        except VerifyMismatchError:
            return False
        except Exception:
            return False
    if password_hash.startswith("$scrypt$"):
        try:
            parts = password_hash.split("$")
            # ['', 'scrypt', 'n=..', 'r=..', 'p=..', salt_hex, hash_hex]
            params = dict(p.split("=", 1) for p in parts[2:5])
            salt = bytes.fromhex(parts[5])
            expected = bytes.fromhex(parts[6])
            digest = hashlib.scrypt(
                password.encode("utf-8"),
                salt=salt,
                n=int(params["n"]),
                r=int(params["r"]),
                p=int(params["p"]),
                dklen=len(expected),
            )
            return hmac.compare_digest(digest, expected)
        except Exception:
            return False
    return False


def hashing_algorithm() -> str:
    """Which algorithm this process uses for new hashes (for docs/tests)."""
    return "argon2id (argon2-cffi)" if _HAS_ARGON2 else "scrypt (hashlib fallback)"
