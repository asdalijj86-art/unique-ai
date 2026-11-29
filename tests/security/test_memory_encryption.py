"""Memory AES-256-GCM encryption tests (security audit fix, Defect 1).

Spec checks covered here: (1) plaintext not visible in the DB after
encrypt, (2) decrypt returns the exact original, (3) two identical
records use different nonces, (4) ciphertext tamper fails, (5)
auth-tag tamper fails, (6) wrong key fails, (7) no key → no plaintext
fallback. Checks (8)–(15) live in test_memory_migration.py and
test_memory_integrity.py.
"""

from __future__ import annotations

import base64
import os

import pytest
from sqlalchemy import text

from database.models import Memory
from memory.service import MemoryService
from security.auth import register_user
from security.memory_encryption import (
    CURRENT_VERSION,
    MemoryEncryptionError,
    MemoryKeyMissingError,
    decrypt_memory,
    encrypt_memory,
    generate_memory_key,
    get_encryption_version,
    is_encrypted,
)

SECRET = "The user likes Urdu poetry, especially Iqbal — اقبال"


def _raw_content(db_session, memory_id):
    return db_session.execute(
        text("SELECT content FROM memories WHERE id = :id"), {"id": memory_id}
    ).scalar_one()


def test_plaintext_not_visible_in_db_after_encrypt(db_session):
    user = register_user(db_session, "owner", "Password123")
    row = MemoryService(db_session, user.id).create_memory(
        content=SECRET, kind="note", persona="shared", title="Poetry"
    )
    raw = _raw_content(db_session, row.id)
    assert raw != SECRET
    assert "Iqbal" not in raw
    assert "اقبال" not in raw
    assert is_encrypted(raw)
    assert get_encryption_version(raw) == CURRENT_VERSION
    # The app layer still sees the exact plaintext.
    assert MemoryService(db_session, user.id).get_memory(row.id).content == SECRET


def test_decrypt_returns_exact_original():
    for original in [
        SECRET,
        "short",
        "x" * 20000,
        "Urdu: مجھے آم بہت پسند ہیں 🥭",  # unicode + emoji round-trip
        "newlines\nand\ttabs",
    ]:
        assert decrypt_memory(encrypt_memory(original)) == original


def test_two_identical_records_use_different_nonces(db_session):
    user = register_user(db_session, "owner", "Password123")
    svc = MemoryService(db_session, user.id)
    first = svc.create_memory(content=SECRET, kind="note", persona="shared")
    second = svc.create_memory(content=SECRET, kind="note", persona="shared")
    raw_first = _raw_content(db_session, first.id)
    raw_second = _raw_content(db_session, second.id)
    assert raw_first != raw_second
    nonce_first = raw_first.split(":")[1]
    nonce_second = raw_second.split(":")[1]
    assert nonce_first != nonce_second
    assert base64.urlsafe_b64decode(nonce_first) != base64.urlsafe_b64decode(nonce_second)
    # …yet both decrypt to the same plaintext.
    assert first.content == second.content == SECRET


def test_ciphertext_tamper_fails():
    token = encrypt_memory(SECRET)
    prefix, nonce, body = token.split(":")
    tampered_body = ("A" if body[0] != "A" else "B") + body[1:]
    with pytest.raises(MemoryEncryptionError):
        decrypt_memory(f"{prefix}:{nonce}:{tampered_body}")


def test_auth_tag_tamper_fails():
    # AES-GCM appends the 16-byte auth tag to the ciphertext, so
    # flipping the LAST characters tampers with the tag itself.
    token = encrypt_memory(SECRET)
    prefix, nonce, body = token.split(":")
    tampered_body = body[:-1] + ("A" if body[-1] != "A" else "B")
    with pytest.raises(MemoryEncryptionError):
        decrypt_memory(f"{prefix}:{nonce}:{tampered_body}")


def test_wrong_key_fails():
    token = encrypt_memory(SECRET)
    other_key = base64.urlsafe_b64decode(generate_memory_key())
    with pytest.raises(MemoryEncryptionError):
        decrypt_memory(token, key=other_key)


def test_no_key_no_plaintext_fallback(db_session, monkeypatch):
    # Encrypting with no key configured fails loudly — nothing is
    # stored as plaintext.
    monkeypatch.delenv("UNIQUE_AI_MEMORY_KEY", raising=False)
    monkeypatch.delenv("UNIQUE_AI_MEMORY_PREVIOUS_KEY", raising=False)
    with pytest.raises(MemoryKeyMissingError):
        encrypt_memory(SECRET)
    user = register_user(db_session, "owner", "Password123")
    with pytest.raises(MemoryKeyMissingError):
        MemoryService(db_session, user.id).create_memory(
            content=SECRET, kind="note", persona="shared"
        )
    assert db_session.query(Memory).count() == 0
    # And a stored ciphertext cannot be read with no key either — no
    # silent empty data.
    key = os.environ.get("UNIQUE_AI_MEMORY_KEY", "")
    assert key == ""  # monkeypatch really removed it
    token = None
    # Re-create the token under a temporary key, then remove the key.
    monkeypatch.setenv("UNIQUE_AI_MEMORY_KEY", generate_memory_key())
    token = encrypt_memory(SECRET)
    monkeypatch.delenv("UNIQUE_AI_MEMORY_KEY", raising=False)
    with pytest.raises((MemoryKeyMissingError, MemoryEncryptionError)):
        decrypt_memory(token)


def test_unknown_version_rejected_safely():
    with pytest.raises(MemoryEncryptionError):
        decrypt_memory("mem-v99:AAAAAAAAAAAAAAAA:AAAAAAAAAAAAAAAA")
    with pytest.raises(MemoryEncryptionError):
        decrypt_memory("not-encrypted-at-all")
    assert get_encryption_version("mem-v99:AA:BB") == "v99"
    assert get_encryption_version("plain text") is None
    assert get_encryption_version("") is None
    assert is_encrypted("plain text") is False
    assert is_encrypted(encrypt_memory(SECRET)) is True


def test_generate_key_is_valid_aes256():
    key = generate_memory_key()
    assert len(base64.urlsafe_b64decode(key)) == 32
    assert generate_memory_key() != key


def test_previous_key_decrypts_after_rotation(monkeypatch):
    old_key = generate_memory_key()
    new_key = generate_memory_key()
    monkeypatch.setenv("UNIQUE_AI_MEMORY_KEY", old_key)
    token = encrypt_memory(SECRET)
    # Key changed; the old key is now the "previous" key.
    monkeypatch.setenv("UNIQUE_AI_MEMORY_KEY", new_key)
    monkeypatch.setenv("UNIQUE_AI_MEMORY_PREVIOUS_KEY", old_key)
    assert decrypt_memory(token) == SECRET
    # …but a token made under the new key does not need the old one.
    monkeypatch.delenv("UNIQUE_AI_MEMORY_PREVIOUS_KEY", raising=False)
    assert decrypt_memory(encrypt_memory(SECRET)) == SECRET
