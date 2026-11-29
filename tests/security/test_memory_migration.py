"""Memory encryption migration tests (security audit fix, Defect 1).

Spec checks covered here: (8) old plaintext records migrate
successfully, (9) already-encrypted records survive migration, (10)
re-running migration does not corrupt data, plus: backup-first,
zero-plaintext verification, partial-migration readability, and
rollback from the pre-migration backup. Checks (1)–(7) live in
test_memory_encryption.py; (11)–(15) in test_memory_integrity.py.
"""

from __future__ import annotations

import json
import os

import pytest
from sqlalchemy import text

from database.models import Memory
from memory.migration import (
    migrate_memory_encryption,
    rollback_memories_from_backup,
    scan_memory_plaintext,
    verify_no_plaintext,
)
from memory.service import MemoryService
from security.auth import register_user
from security.memory_encryption import (
    MemoryKeyMissingError,
    encrypt_memory,
    is_encrypted,
)


def _insert_legacy_plaintext(db_session, user_id, content, **kw):
    """Insert a memory row as raw plaintext, exactly as the pre-fix
    app stored it — bypassing the ORM so no encryption happens."""
    db_session.execute(
        text(
            "INSERT INTO memories (user_id, persona, kind, title, content, "
            "project_id, created_at, updated_at) VALUES "
            "(:user_id, :persona, :kind, :title, :content, NULL, "
            "datetime('now'), datetime('now'))"
        ),
        {
            "user_id": user_id,
            "persona": kw.get("persona", "shared"),
            "kind": kw.get("kind", "note"),
            "title": kw.get("title", ""),
            "content": content,
        },
    )
    db_session.commit()
    return db_session.execute(text("SELECT MAX(id) FROM memories")).scalar_one()


def _raw_content(db_session, memory_id):
    return db_session.execute(
        text("SELECT content FROM memories WHERE id = :id"), {"id": memory_id}
    ).scalar_one()


def _raw_row(db_session, memory_id):
    row = db_session.execute(
        text(
            "SELECT id, user_id, persona, kind, title, content, created_at "
            "FROM memories WHERE id = :id"
        ),
        {"id": memory_id},
    ).first()
    return dict(zip(("id", "user_id", "persona", "kind", "title", "content", "created_at"), row))


def test_old_plaintext_records_migrate_successfully(db_session, tmp_path):
    user = register_user(db_session, "owner", "Password123")
    first_id = _insert_legacy_plaintext(
        db_session, user.id, "The user likes mangoes.", title="Fruit"
    )
    second_id = _insert_legacy_plaintext(
        db_session, user.id, "Iqbal is the favourite poet.", title="Poetry"
    )
    assert scan_memory_plaintext(db_session)["plaintext"] == 2

    result = migrate_memory_encryption(db_session, backup_dir=str(tmp_path))
    assert result["encrypted"] == 2
    assert result["already_encrypted"] == 0
    assert result["failed"] == []
    assert result["zero_plaintext"] is True
    assert result["backup_files"], "migration must back up first"
    assert os.path.exists(result["backup_files"][0])

    # Content, id, relations, dates and metadata are preserved.
    for memory_id, original in (
        (first_id, "The user likes mangoes."),
        (second_id, "Iqbal is the favourite poet."),
    ):
        assert is_encrypted(_raw_content(db_session, memory_id))
        assert MemoryService(db_session, user.id).get_memory(memory_id).content == original
    row = _raw_row(db_session, first_id)
    assert row["title"] == "Fruit" and row["user_id"] == user.id
    assert row["created_at"] is not None
    assert verify_no_plaintext(db_session)["zero_plaintext"] is True


def test_already_encrypted_records_survive_migration(db_session, tmp_path):
    user = register_user(db_session, "owner", "Password123")
    svc = MemoryService(db_session, user.id)
    row = svc.create_memory(content="Already secret.", kind="note", persona="shared")
    token_before = _raw_content(db_session, row.id)
    legacy_id = _insert_legacy_plaintext(
        db_session, user.id, "Old plain note.", title="Old"
    )

    result = migrate_memory_encryption(db_session, backup_dir=str(tmp_path))
    assert result["encrypted"] == 1
    assert result["already_encrypted"] == 1
    assert _raw_content(db_session, row.id) == token_before  # untouched
    assert svc.get_memory(row.id).content == "Already secret."
    assert svc.get_memory(legacy_id).content == "Old plain note."


def test_rerunning_migration_does_not_corrupt_data(db_session, tmp_path):
    user = register_user(db_session, "owner", "Password123")
    legacy_id = _insert_legacy_plaintext(
        db_session, user.id, "Migrate me once, migrate me twice.", title="Twice"
    )
    first = migrate_memory_encryption(db_session, backup_dir=str(tmp_path))
    token_after_first = _raw_content(db_session, legacy_id)
    second = migrate_memory_encryption(db_session, backup_dir=str(tmp_path))
    assert second["encrypted"] == 0
    assert second["already_encrypted"] == 1
    assert second["failed"] == []
    assert _raw_content(db_session, legacy_id) == token_after_first
    assert (
        MemoryService(db_session, user.id).get_memory(legacy_id).content
        == "Migrate me once, migrate me twice."
    )
    # A third run is still a no-op.
    third = migrate_memory_encryption(db_session, backup_dir=str(tmp_path))
    assert third["encrypted"] == 0 and third["zero_plaintext"] is True


def test_partially_migrated_state_stays_readable(db_session, tmp_path):
    user = register_user(db_session, "owner", "Password123")
    svc = MemoryService(db_session, user.id)
    encrypted = svc.create_memory(content="New encrypted note.", kind="note")
    legacy_id = _insert_legacy_plaintext(db_session, user.id, "Old plain note.")
    # Before migration: BOTH are readable through the service.
    assert svc.get_memory(encrypted.id).content == "New encrypted note."
    assert svc.get_memory(legacy_id).content == "Old plain note."
    assert {m.content for m in svc.list_memories()} == {
        "Old plain note.",
        "New encrypted note.",
    }
    # Search scores the decrypted text on both kinds of row.
    found = svc.search("plain")
    assert [m["content"] for m in found["memories"]] == ["Old plain note."]


def test_migration_backup_is_a_real_restorable_backup(db_session, tmp_path):
    user = register_user(db_session, "owner", "Password123")
    legacy_id = _insert_legacy_plaintext(
        db_session, user.id, "Back me up before you encrypt me.", title="Keep"
    )
    result = migrate_memory_encryption(db_session, backup_dir=str(tmp_path))
    with open(result["backup_files"][0], encoding="utf-8") as fh:
        envelope = json.load(fh)
    assert envelope["format"] == "unique-ai-memory-backup"
    assert envelope["encrypted"] is True  # Fernet, via the backup service
    # Rollback from that backup restores the memory, readable again.
    db_session.query(Memory).filter(Memory.user_id == user.id).delete()
    db_session.commit()
    assert db_session.query(Memory).count() == 0
    counts = rollback_memories_from_backup(
        db_session, user.id, result["backup_files"][0]
    )
    assert counts["imported"] == 1
    restored = MemoryService(db_session, user.id).list_memories()
    assert len(restored) == 1
    assert restored[0].content == "Back me up before you encrypt me."
    assert restored[0].title == "Keep"
    assert verify_no_plaintext(db_session)["zero_plaintext"] is True


def test_migration_without_key_fails_loudly_and_changes_nothing(
    db_session, tmp_path, monkeypatch
):
    user = register_user(db_session, "owner", "Password123")
    legacy_id = _insert_legacy_plaintext(db_session, user.id, "Do not touch me.")
    monkeypatch.delenv("UNIQUE_AI_MEMORY_KEY", raising=False)
    monkeypatch.delenv("UNIQUE_AI_MEMORY_PREVIOUS_KEY", raising=False)
    with pytest.raises(MemoryKeyMissingError):
        migrate_memory_encryption(db_session, backup_dir=str(tmp_path))
    assert _raw_content(db_session, legacy_id) == "Do not touch me."
    assert scan_memory_plaintext(db_session)["plaintext"] == 1


def test_rekey_reads_with_old_key_and_reencrypts_with_new(db_session, monkeypatch):
    from security.memory_encryption import generate_memory_key
    from memory.migration import rekey_memories
    import base64

    user = register_user(db_session, "owner", "Password123")
    svc = MemoryService(db_session, user.id)
    row = svc.create_memory(content="Rotate me.", kind="note")
    old_token = _raw_content(db_session, row.id)
    old_key = base64.urlsafe_b64decode(os.environ["UNIQUE_AI_MEMORY_KEY"])
    new_key_b64 = generate_memory_key()
    new_key = base64.urlsafe_b64decode(new_key_b64)
    result = rekey_memories(db_session, old_key, new_key)
    assert result["rekeyed"] == 1
    assert result["failed"] == []
    # Only once the NEW key is the configured key can the row be read
    # again — reading it under the old configured key must fail, which
    # is the loud-failure rule, not a bug.
    monkeypatch.setenv("UNIQUE_AI_MEMORY_KEY", new_key_b64)
    assert _raw_content(db_session, row.id) != old_token
    assert svc.get_memory(row.id).content == "Rotate me."
