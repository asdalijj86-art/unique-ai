"""Secure full-app backup + restore (Master Plan 1, Phase 13, plan §12).

A full backup is everything the owner would need to rebuild the app
on a fresh install:

- memory (the Phase 5 export document: memories, conversations,
  messages, preferences, projects, agent tasks),
- agent permissions (all seven agents × all permissions),
- voice settings (the ``voice.*`` preference rows),
- integration metadata — WHICH integrations are configured and which
  credential names they need, never credential VALUES (credentials
  live in environment variables on the server and are never stored
  in the database, so there is nothing secret to leak here),
- a note of whether the Master Lock was on (informational only — a
  restore never silently locks or unlocks the app).

The envelope is Fernet-encrypted when ``UNIQUE_AI_SECRET_KEY`` is
set (``"encrypted": true``) and honestly plaintext (``"encrypted":
false``) when it is not — exactly like the Phase 5 memory backup.
Restore requires an explicit confirmation (``confirm: true``) AND the
backup's own id, so a restore can never happen by accident or from
the wrong file. ``mode`` is stated explicitly: ``"merge"`` (default)
adds what is missing, ``"replace"`` wipes the owner's memory +
permissions first and then imports everything.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session as SASession

from memory.service import (
    BACKUP_FORMAT as _MEMORY_BACKUP_FORMAT,  # noqa: F401  (re-exported for clarity)
    EXPORT_FORMAT,
    EXPORT_VERSION,
    export_memory,
    import_memory,
)
from security.audit import write_audit_log
from security.permissions import (
    PERMISSIONS,
    get_permissions,
    set_agent_permissions,
)
from security.secrets import SecretKeyMissingError, decrypt_secret, encrypt_secret

FULL_BACKUP_FORMAT = "unique-ai-full-backup"
FULL_BACKUP_VERSION = 1

AUDIT_BACKUP_CREATED = "security.backup_created"
AUDIT_BACKUP_RESTORED = "security.backup_restored"

# Preference keys that must never be copied into a backup document:
# anything that could hold a secret (none exist today — credentials are
# env-only — but the filter stays so a future preference can never leak).
_SECRET_KEY_HINTS = ("secret", "token", "password", "api_key", "apikey", "private")


class BackupError(ValueError):
    """A backup/restore operation failed (message is safe to show)."""


class BackupValidationError(BackupError):
    """Bad envelope, missing confirmation, or a wrong backup id."""


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_preferences(db: SASession, user_id: int) -> list[dict]:
    """All preference rows except anything that smells like a secret."""
    from database.models import Preference

    rows = db.query(Preference).filter(Preference.user_id == user_id).all()
    out = []
    for row in rows:
        key_lower = (row.key or "").lower()
        if any(hint in key_lower for hint in _SECRET_KEY_HINTS):
            continue
        out.append({"key": row.key, "value": row.value})
    return out


def build_full_backup(
    db: SASession, user_id: int, integrations: list[dict] | None = None
) -> dict:
    """Build the encrypted full-backup envelope for one user.

    ``integrations`` is the ``IntegrationService.list_integrations()``
    output (or None — then the integrations section is empty and the
    doc says so). Only metadata is recorded: names, statuses, and
    which credential env vars are configured — never a value.
    """
    document = {
        "format": FULL_BACKUP_FORMAT,
        "version": FULL_BACKUP_VERSION,
        "id": uuid.uuid4().hex,
        "created_at": _utcnow_iso(),
        "memory": export_memory(db, user_id),
        "agent_permissions": get_permissions(db, user_id),
        "preferences": _safe_preferences(db, user_id),
        "integrations": [
            {
                "name": entry.get("name"),
                "status": entry.get("status"),
                "configured_credentials": [
                    cred.get("env_var")
                    for cred in entry.get("required_credentials", [])
                    if cred.get("configured")
                ],
            }
            for entry in (integrations or [])
        ],
        "security": {
            "master_lock_note": (
                "The Master Lock state is NOT restored by a backup: a "
                "restore never silently locks or unlocks the app."
            ),
        },
    }
    try:
        token = encrypt_secret(json.dumps(document, ensure_ascii=False))
    except SecretKeyMissingError:
        envelope = {
            "format": FULL_BACKUP_FORMAT,
            "version": FULL_BACKUP_VERSION,
            "id": document["id"],
            "created_at": document["created_at"],
            "encrypted": False,
            "data": document,
        }
    else:
        envelope = {
            "format": FULL_BACKUP_FORMAT,
            "version": FULL_BACKUP_VERSION,
            "id": document["id"],
            "created_at": document["created_at"],
            "encrypted": True,
            "data": token,
        }
    write_audit_log(
        db,
        AUDIT_BACKUP_CREATED,
        user_id=user_id,
        detail=(
            f"Full backup {document['id']} created "
            f"(encrypted={envelope['encrypted']}, "
            f"{len(document['memory']['memories'])} memories, "
            f"{len(document['memory']['conversations'])} conversations)."
        ),
    )
    return envelope


def _unwrap_full_backup(payload: dict) -> dict:
    """Decrypt (when encrypted) and validate a full-backup envelope,
    returning the document. Raises BackupValidationError."""
    if not isinstance(payload, dict):
        raise BackupValidationError("Backup must be a JSON object.")
    if payload.get("format") != FULL_BACKUP_FORMAT:
        raise BackupValidationError(
            "Unknown backup format: expected 'unique-ai-full-backup'."
        )
    if payload.get("version") != FULL_BACKUP_VERSION:
        raise BackupValidationError(
            f"Unsupported full-backup version: {payload.get('version')!r}."
        )
    if payload.get("encrypted"):
        try:
            text = decrypt_secret(str(payload.get("data", "")))
        except SecretKeyMissingError as exc:
            raise BackupValidationError(
                "This backup is encrypted but no UNIQUE_AI_SECRET_KEY is "
                "configured, so it cannot be decrypted."
            ) from exc
        except ValueError as exc:
            raise BackupValidationError(
                "Could not decrypt this backup: invalid token or wrong key."
            ) from exc
        try:
            document = json.loads(text)
        except ValueError as exc:
            raise BackupValidationError("Decrypted backup is not valid JSON.") from exc
        if not isinstance(document, dict):
            raise BackupValidationError("Decrypted backup is not a JSON object.")
        return document
    document = payload.get("data")
    if not isinstance(document, dict):
        raise BackupValidationError("Plaintext backup has no backup document.")
    return document


def restore_full_backup(
    db: SASession,
    user_id: int,
    payload: dict,
    mode: str = "merge",
    confirm: bool = False,
    backup_id: str | None = None,
) -> dict:
    """Restore a full backup. Requires BOTH ``confirm=True`` and the
    backup's own ``id`` (``backup_id``) — a restore without either is
    refused and nothing is changed.

    ``mode="merge"`` adds what is missing (memories merge, preferences
    upsert, permissions upsert). ``mode="replace"`` wipes the owner's
    memories/conversations/preferences/projects/agent tasks (via the
    Phase 5 import, which preserves ``active_persona``) AND all of the
    owner's agent-permission rows first, then imports everything.
    Returns per-section counts. Audited.
    """
    if mode not in ("merge", "replace"):
        raise BackupValidationError("mode must be 'merge' or 'replace'.")
    if confirm is not True:
        raise BackupValidationError(
            "Restore requires explicit confirmation: pass confirm=true."
        )
    document = _unwrap_full_backup(payload)
    if document.get("format") != FULL_BACKUP_FORMAT or document.get("version") != FULL_BACKUP_VERSION:
        raise BackupValidationError(
            "Unknown backup format: expected 'unique-ai-full-backup' version 1."
        )
    expected_id = document.get("id")
    if not backup_id or backup_id != expected_id:
        raise BackupValidationError(
            "Restore requires the backup's own id (backup_id) — it does "
            "not match this backup file."
        )

    if mode == "replace":
        from database.models import AgentPermission

        db.query(AgentPermission).filter(AgentPermission.user_id == user_id).delete()

    memory_result = {"mode": mode, "counts": {}, "skipped_reasons": []}
    memory_doc = document.get("memory")
    if isinstance(memory_doc, dict) and memory_doc.get("format") == EXPORT_FORMAT:
        memory_result = import_memory(db, user_id, memory_doc, mode=mode)

    permissions_imported = 0
    agent_permissions = document.get("agent_permissions") or {}
    if isinstance(agent_permissions, dict):
        from security.permissions import (
            PermissionValidationError as _PermError,
        )
        from security.permissions import (
            get_agent_permissions as _get_perms,
        )

        for agent, perms in agent_permissions.items():
            if not isinstance(perms, dict):
                continue
            try:
                current = _get_perms(db, user_id, agent)
            except _PermError:
                continue  # unknown agent name in the backup — skip it
            changed = {
                name: value
                for name, value in perms.items()
                if name in PERMISSIONS and isinstance(value, bool)
            }
            if not changed:
                continue
            # Skip agents whose permissions already match — otherwise
            # every restore writes seven noisy "no change" audit rows.
            changed = {k: v for k, v in changed.items() if current.get(k) != v}
            if not changed:
                continue
            set_agent_permissions(db, user_id, agent, changed)
            permissions_imported += len(changed)

    preferences_imported = 0
    for item in document.get("preferences") or []:
        if not isinstance(item, dict) or not (item.get("key") or "").strip():
            continue
        key = item["key"].strip()[:128]
        if any(hint in key.lower() for hint in _SECRET_KEY_HINTS):
            continue
        from memory.service import MemoryService

        MemoryService(db, user_id).set_preference(key, item.get("value") or "")
        preferences_imported += 1

    db.commit()
    write_audit_log(
        db,
        AUDIT_BACKUP_RESTORED,
        user_id=user_id,
        detail=(
            f"Full backup {expected_id} restored (mode={mode}): "
            f"memories={memory_result['counts'].get('memories', {}).get('imported', 0)}, "
            f"permissions={permissions_imported}, "
            f"preferences={preferences_imported}."
        ),
    )
    return {
        "mode": mode,
        "backup_id": expected_id,
        "memory": memory_result,
        "permissions_imported": permissions_imported,
        "preferences_imported": preferences_imported,
        "integrations_restored": False,
        "integrations_note": (
            "Integration credentials are never in a backup — re-add them "
            "as environment variables on the server; the backup only "
            "records which ones were configured."
        ),
    }
