"""UNIQUE AI security layer (Master Plan 1, Phase 2, plan §12)."""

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
    validate_password,
)
from security.hashing import hash_password, hashing_algorithm, verify_password
from security.secrets import SecretKeyMissingError, decrypt_secret, encrypt_secret, generate_key
from security.tokens import expiry_datetime, generate_token, hash_token

__all__ = [
    "EVENT_LOGIN_FAILURE",
    "EVENT_LOGIN_SUCCESS",
    "EVENT_LOGOUT",
    "EVENT_REGISTER",
    "AuthError",
    "SecretKeyMissingError",
    "decrypt_secret",
    "encrypt_secret",
    "expiry_datetime",
    "generate_key",
    "generate_token",
    "get_user_from_token",
    "hash_password",
    "hash_token",
    "hashing_algorithm",
    "login",
    "logout",
    "register_user",
    "validate_password",
    "verify_password",
]
