"""One-time migration: encrypt legacy plaintext memory rows with
AES-256-GCM (security audit fix, Defect 1).

Rules (from the fix spec):
- BACKUP FIRST, using the existing backup service
  (``memory/service.py: make_backup`` — Fernet-encrypted when
  ``UNIQUE_AI_SECRET_KEY`` is set). The backup file is written before
  any row is touched; the migration refuses to run without a backup
  unless explicitly told ``backup=False`` by the caller.
- Identify every old plaintext ``memories.content`` row, encrypt each
  with AES-GCM, preserve id / relations / dates / owner / metadata
  (only the ``content`` column value changes; ``updated_at`` is left
  alone by writing with raw SQL, not the ORM).
- IDEMPOTENT: already-encrypted rows are recognised by their
  ``mem-v1:`` prefix and left untouched; re-running the migration
  never corrupts them and changes nothing.
- Per-record success/failure is recorded; one bad row never aborts
  the rest. After the run, a raw scan verifies ZERO plaintext rows
  remain.
- The system recognises a partially-migrated state at all times:
  legacy plaintext rows stay readable through the ORM until they are
  migrated (``EncryptedMemoryText`` passthrough).
- ROLLBACK: restore the memories section from the pre-migration
  backup file with :func:`rollback_memories_from_backup` (memories
  only — conversations, preferences, projects and tasks are untouched).
  Without the memory key, encrypted memory cannot be recovered — the
  pre-migration backup is the recovery path (see
  ``documentation/security.md``).

All reads/writes here use RAW SQL (``sqlalchemy.text``), deliberately
bypassing the ORM: the ORM would decrypt on read and re-encrypt on
write, which would hide exactly the distinction (plaintext vs
ciphertext) this migration must see.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session as SASession

from memory.service import _unwrap_backup, import_memory, make_backup
from security.memory_encryption import (
    MemoryEncryptionError,
    decrypt_memory,
    encrypt_memory,
    is_encrypted,
)

AUDIT_MIGRATION = "memory.encryption_migrated"


def _raw_rows(db: SASession, user_id: int | None = None) -> list[dict]:
    """Raw (id, user_id, content) rows — ciphertext exactly as stored."""
    sql = "SELECT id, user_id, content FROM memories"
    params: dict = {}
    if user_id is not None:
        sql += " WHERE user_id = :user_id"
        params["user_id"] = user_id
    sql += " ORDER BY id"
    return [
        {"id": row[0], "user_id": row[1], "content": row[2]}
        for row in db.execute(text(sql), params).all()
    ]


def scan_memory_plaintext(db: SASession, user_id: int | None = None) -> dict:
    """Classify every memory row by its stored value. No writes."""
    rows = _raw_rows(db, user_id)
    result = {
        "total": len(rows),
        "encrypted": 0,
        "plaintext": 0,
        "empty": 0,
        "plaintext_ids": [],
    }
    for row in rows:
        value = row["content"] or ""
        if value == "":
            result["empty"] += 1
        elif is_encrypted(value):
            result["encrypted"] += 1
        else:
            result["plaintext"] += 1
            result["plaintext_ids"].append(row["id"])
    return result


def verify_no_plaintext(db: SASession, user_id: int | None = None) -> dict:
    """True proof after migration: a raw scan finds zero plaintext rows."""
    scan = scan_memory_plaintext(db, user_id)
    scan["zero_plaintext"] = scan["plaintext"] == 0
    return scan


def _user_ids_with_memories(db: SASession, user_id: int | None) -> list[int]:
    if user_id is not None:
        return [user_id]
    rows = db.execute(text("SELECT DISTINCT user_id FROM memories")).all()
    return [row[0] for row in rows]


def _backup_all(db: SASession, user_ids: list[int], backup_dir: str) -> list[str]:
    """One pre-migration backup file per user, via the existing backup
    service. Returns the file paths written."""
    os.makedirs(backup_dir, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    paths = []
    for uid in user_ids:
        envelope = make_backup(db, uid)
        path = os.path.join(
            backup_dir, f"memory-pre-migration-user{uid}-{stamp}.json"
        )
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(envelope, fh, ensure_ascii=False)
        paths.append(path)
    return paths


def migrate_memory_encryption(
    db: SASession,
    user_id: int | None = None,
    backup_dir: str | None = None,
    backup: bool = True,
) -> dict:
    """Encrypt every legacy plaintext memory row (idempotent).

    Returns ``{"backup_files", "total", "encrypted", "already_encrypted",
    "empty", "failed": [{"id", "error"}], "plaintext_remaining",
    "zero_plaintext"}``. ``failed`` entries carry safe messages only —
    never memory content.
    """
    # Fail loudly before touching anything when there is no key: a
    # migration that silently left plaintext behind would be a lie.
    encrypt_memory("migration key check")
    user_ids = _user_ids_with_memories(db, user_id)
    backup_files: list[str] = []
    if backup:
        if backup_dir is None:
            backup_dir = os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "backups",
            )
        backup_files = _backup_all(db, user_ids, backup_dir)

    result: dict = {
        "backup_files": backup_files,
        "total": 0,
        "encrypted": 0,
        "already_encrypted": 0,
        "empty": 0,
        "failed": [],
        "plaintext_remaining": 0,
        "zero_plaintext": False,
    }
    for row in _raw_rows(db, user_id):
        result["total"] += 1
        value = row["content"] or ""
        if value == "":
            result["empty"] += 1
            continue
        if is_encrypted(value):
            result["already_encrypted"] += 1
            continue
        try:
            token = encrypt_memory(value)
        except Exception as exc:  # key/config problem — record, keep going
            result["failed"].append({"id": row["id"], "error": str(exc)})
            continue
        db.execute(
            text("UPDATE memories SET content = :content WHERE id = :id"),
            {"content": token, "id": row["id"]},
        )
        db.commit()
        result["encrypted"] += 1

    from security.audit import write_audit_log

    for uid in user_ids:
        write_audit_log(
            db,
            AUDIT_MIGRATION,
            user_id=uid,
            detail=(
                f"Memory encryption migration: {result['encrypted']} rows "
                f"encrypted, {result['already_encrypted']} already encrypted, "
                f"{len(result['failed'])} failed."
            ),
        )
    final = verify_no_plaintext(db, user_id)
    result["plaintext_remaining"] = final["plaintext"]
    result["zero_plaintext"] = final["zero_plaintext"]
    return result


def rollback_memories_from_backup(
    db: SASession, user_id: int, backup_path: str
) -> dict:
    """Restore ONLY the user's memories from a pre-migration backup
    file (the envelope written by :func:`migrate_memory_encryption`).

    The backup's memories are re-created through the normal import
    path (mode ``replace`` for the memories section), so they are
    stored encrypted under the current key. Conversations,
    preferences, projects and agent tasks are NOT touched.
    Returns the import counts for the memories section.
    """
    with open(backup_path, "r", encoding="utf-8") as fh:
        envelope = json.load(fh)
    # Unwrap the memory-backup envelope to the export document.
    document = _unwrap_backup(envelope)
    memories_only = {
        "format": document.get("format"),
        "version": document.get("version"),
        "memories": document.get("memories", []),
        "conversations": [],
        "messages": [],
        "preferences": [],
        "projects": [],
        "agent_tasks": [],
    }
    # Memories ONLY: delete just the user's memory rows first, then
    # merge-import the backup's memories. (import_memory "replace"
    # would also wipe conversations/preferences/projects/tasks — NOT
    # what a memory rollback should do.)
    from database.models import Memory

    db.query(Memory).filter(Memory.user_id == user_id).delete()
    db.commit()
    result = import_memory(db, user_id, memories_only, mode="merge")
    return result["counts"]["memories"]


def rekey_memories(
    db: SASession,
    old_key: bytes,
    new_key: bytes,
    user_id: int | None = None,
) -> dict:
    """Key rotation: read each encrypted row with ``old_key`` and
    re-encrypt with ``new_key``. Plaintext (unmigrated) rows are left
    alone — run the migration for those. Returns counts; a row that
    does not decrypt with the old key is recorded as failed, never
    overwritten, so no data is lost by a wrong old key.
    """
    result: dict = {
        "total": 0,
        "rekeyed": 0,
        "already_plaintext": 0,
        "failed": [],
    }
    for row in _raw_rows(db, user_id):
        result["total"] += 1
        value = row["content"] or ""
        if value == "" or not is_encrypted(value):
            result["already_plaintext"] += 1
            continue
        try:
            plaintext = decrypt_memory(value, key=old_key)
            token = encrypt_memory(plaintext, key=new_key)
        except MemoryEncryptionError as exc:
            result["failed"].append({"id": row["id"], "error": str(exc)})
            continue
        db.execute(
            text("UPDATE memories SET content = :content WHERE id = :id"),
            {"content": token, "id": row["id"]},
        )
        db.commit()
        result["rekeyed"] += 1
    return result
