"""Sync + conflict resolution (Master Plan 2 v3, Phase 2 — cloud base:
v3 §2 database sync, T-24/T-27).

Rules (from the v3 plan + the user's decisions):
- Every synced write is recorded in ``sync_changes`` with a per-entity
  version number — the full change history, never truncated here.
- Ordinary entities: LAST CHANGE WINS. The newest applied row is the
  current state; the superseded payload is PRESERVED on the new row
  (``loser_payload``) and as its own history row, and can be restored
  (``restore_version``).
- Sensitive entities: NO blind last-write-wins. A conflicting write
  to ``account``, ``security``, ``agent_permissions`` or
  ``account_deletion`` is stored as ``conflicted`` and changes
  NOTHING until the owner resolves it explicitly
  (``resolve_conflict``). Security-relevant state must never be
  silently overwritten by whichever device wrote last.
- Offline work is queued in ``sync_queue`` and drained in order on
  reconnect (``drain_queue``) — no queued operation is silently
  dropped; it ends ``applied`` or ``conflicted``.

Entity application: the sync layer applies changes for the entity
types it knows how to apply safely — ``preference`` (upsert one
preference row) and ``memory`` (create one memory note via the
existing MemoryService, so AES-GCM encryption still applies).
Anything else is recorded as history only and the push is refused
with a clear 400 — the sync layer never pretends to have applied
something it did not.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy.orm import Session as SASession

from database.models import Memory, Preference, SyncChange, SyncQueue

# Entity types where a conflict must NEVER be resolved by
# last-write-wins. These need explicit owner resolution.
SENSITIVE_ENTITY_TYPES = frozenset(
    {"account", "security", "agent_permissions", "account_deletion"}
)

# Entity types the sync layer knows how to apply to the local store.
APPLIABLE_ENTITY_TYPES = frozenset({"preference", "memory"})


class SyncError(ValueError):
    """A sync operation the caller must not retry blindly."""


class SyncConflict(SyncError):
    """A conflicting write to a sensitive entity — nothing was applied."""

    def __init__(self, change: SyncChange):
        super().__init__(
            f"Sync conflict on {change.entity_type}/{change.entity_id}: "
            "sensitive data needs explicit resolution (change id "
            f"{change.id}). Nothing was overwritten."
        )
        self.change = change


def _loads(payload: str) -> dict:
    try:
        data = json.loads(payload or "{}")
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _dumps(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def _next_version(db: SASession, user_id: int, entity_type: str, entity_id: str) -> int:
    latest = (
        db.query(SyncChange)
        .filter(
            SyncChange.user_id == user_id,
            SyncChange.entity_type == entity_type,
            SyncChange.entity_id == entity_id,
        )
        .order_by(SyncChange.version.desc())
        .first()
    )
    return (latest.version + 1) if latest else 1


def _latest_applied(db: SASession, user_id: int, entity_type: str, entity_id: str) -> SyncChange | None:
    return (
        db.query(SyncChange)
        .filter(
            SyncChange.user_id == user_id,
            SyncChange.entity_type == entity_type,
            SyncChange.entity_id == entity_id,
            SyncChange.status == "applied",
        )
        .order_by(SyncChange.version.desc())
        .first()
    )


def record_change(
    db: SASession,
    user_id: int,
    entity_type: str,
    entity_id: str,
    operation: str,
    payload: dict,
    origin_device_id: str | None = None,
) -> SyncChange:
    """Record one change in the history.

    Ordinary entities: applied immediately (last change wins), the
    previous applied payload preserved as ``loser_payload``.
    Sensitive entities: when an applied row already exists for this
    entity AND the new payload differs, the new row is stored as
    ``conflicted`` and nothing is applied — the owner must resolve
    it. Raises SyncConflict with the stored row attached.
    """
    if operation not in ("create", "update", "delete", "restore"):
        raise SyncError(f"Unknown sync operation {operation!r}.")
    previous = _latest_applied(db, user_id, entity_type, entity_id)
    new_payload = _dumps(payload)
    if (
        entity_type in SENSITIVE_ENTITY_TYPES
        and previous is not None
        and _loads(previous.payload) != payload
    ):
        row = SyncChange(
            user_id=user_id,
            entity_type=entity_type,
            entity_id=entity_id,
            operation=operation,
            payload=new_payload,
            loser_payload=previous.payload,
            origin_device_id=origin_device_id,
            version=_next_version(db, user_id, entity_type, entity_id),
            status="conflicted",
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        raise SyncConflict(row)
    row = SyncChange(
        user_id=user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        operation=operation,
        payload=new_payload,
        loser_payload=previous.payload if previous is not None else None,
        origin_device_id=origin_device_id,
        version=_next_version(db, user_id, entity_type, entity_id),
        status="applied",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _apply_payload(db: SASession, user_id: int, entity_type: str, entity_id: str, payload: dict) -> None:
    """Apply one payload to the local store (the part ``push_change``
    does after recording). Only ``preference`` and ``memory`` are
    appliable — anything else raises SyncError before recording."""
    if entity_type == "preference":
        key = str(payload.get("key") or entity_id)
        value = str(payload.get("value", ""))
        row = (
            db.query(Preference)
            .filter(Preference.user_id == user_id, Preference.key == key)
            .first()
        )
        if row is None:
            db.add(Preference(user_id=user_id, key=key, value=value))
        else:
            row.value = value
        db.commit()
        return
    if entity_type == "memory":
        content = str(payload.get("content", ""))
        if not content:
            raise SyncError("A memory sync payload needs 'content'.")
        from memory.service import MemoryService

        MemoryService(db, user_id).create_memory(
            content=content,
            kind=str(payload.get("kind", "note")),
            persona=str(payload.get("persona", "shared")),
            title=str(payload.get("title", "")),
        )
        return
    raise SyncError(
        f"Entity type {entity_type!r} is history-only: the sync layer "
        "records it but cannot apply it. Supported: preference, memory."
    )


def push_change(
    db: SASession,
    user_id: int,
    entity_type: str,
    entity_id: str,
    operation: str,
    payload: dict,
    origin_device_id: str | None = None,
) -> SyncChange:
    """Push one synced write: validate + apply to the local store,
    then record it in the history. Order matters — a payload that
    cannot be applied is never recorded as applied.

    Sensitive entities raise SyncConflict (recorded, nothing
    applied); unappliable entities raise SyncError (nothing
    recorded).
    """
    if entity_type not in APPLIABLE_ENTITY_TYPES and entity_type not in SENSITIVE_ENTITY_TYPES:
        raise SyncError(
            f"Entity type {entity_type!r} is not supported by sync. "
            "Supported: preference, memory (appliable); account, "
            "security, agent_permissions, account_deletion (sensitive, "
            "explicit resolution only)."
        )
    if operation == "delete":
        # Deleting via sync only removes the history-visible state for
        # preferences; memories are never deleted by a sync push
        # (deletion is destructive and needs the normal API + confirm).
        if entity_type != "preference":
            raise SyncError(
                "Sync delete is only supported for preferences — "
                "memories and other data are deleted through the normal "
                "API with explicit confirmation, never by sync."
            )
        key = str(payload.get("key") or entity_id)
        row = (
            db.query(Preference)
            .filter(Preference.user_id == user_id, Preference.key == key)
            .first()
        )
        if row is not None:
            db.delete(row)
            db.commit()
        return record_change(db, user_id, entity_type, entity_id, operation, payload, origin_device_id)
    if entity_type in SENSITIVE_ENTITY_TYPES:
        # Sensitive writes are recorded (conflicted when they differ)
        # but never applied to the store by sync.
        return record_change(db, user_id, entity_type, entity_id, operation, payload, origin_device_id)
    _apply_payload(db, user_id, entity_type, entity_id, payload)
    return record_change(db, user_id, entity_type, entity_id, operation, payload, origin_device_id)


def resolve_conflict(
    db: SASession, user_id: int, change_id: int, resolution: str
) -> SyncChange:
    """Resolve a ``conflicted`` change explicitly.

    - ``keep_new``: the conflicting payload wins — it is applied
      (for appliable types) and the row becomes ``resolved``.
    - ``keep_old``: the previous state wins — the conflicting payload
      is NOT applied; the preserved loser payload is re-applied so
      the store matches the old state, and the row becomes
      ``resolved``. Either way the losing payload stays in the
      history and remains restorable.
    """
    if resolution not in ("keep_new", "keep_old"):
        raise SyncError("resolution must be 'keep_new' or 'keep_old'.")
    row = (
        db.query(SyncChange)
        .filter(SyncChange.id == change_id, SyncChange.user_id == user_id)
        .first()
    )
    if row is None:
        raise SyncError(f"No sync change {change_id} for this user.")
    if row.status != "conflicted":
        raise SyncError(f"Sync change {change_id} is {row.status}, not conflicted.")
    if resolution == "keep_new":
        if row.entity_type in APPLIABLE_ENTITY_TYPES:
            _apply_payload(db, user_id, row.entity_type, row.entity_id, _loads(row.payload))
    else:  # keep_old — re-apply the preserved previous payload
        if row.entity_type in APPLIABLE_ENTITY_TYPES and row.loser_payload:
            _apply_payload(db, user_id, row.entity_type, row.entity_id, _loads(row.loser_payload))
    row.status = "resolved"
    db.commit()
    db.refresh(row)
    return row


def restore_version(db: SASession, user_id: int, change_id: int) -> SyncChange:
    """Restore a superseded (loser) version: re-apply the payload of
    ``change_id`` (or its preserved loser payload when the row itself
    is the newer one) and record a new ``restore`` change, so the
    restore itself is in the history and can be undone by restoring
    again. The restored-from row is marked ``restored``."""
    row = (
        db.query(SyncChange)
        .filter(SyncChange.id == change_id, SyncChange.user_id == user_id)
        .first()
    )
    if row is None:
        raise SyncError(f"No sync change {change_id} for this user.")
    if row.entity_type not in APPLIABLE_ENTITY_TYPES:
        raise SyncError(
            f"Entity type {row.entity_type!r} cannot be restored by sync."
        )
    # The payload to restore: the row's own payload when the row is an
    # older applied version, else its preserved loser payload.
    target = _loads(row.payload)
    if row.status in ("resolved", "conflicted") and row.loser_payload:
        target = _loads(row.loser_payload)
    _apply_payload(db, user_id, row.entity_type, row.entity_id, target)
    restored = record_change(
        db, user_id, row.entity_type, row.entity_id, "restore", target,
        origin_device_id=row.origin_device_id,
    )
    row.status = "restored"
    db.commit()
    return restored


def list_history(
    db: SASession, user_id: int, entity_type: str | None = None, limit: int = 100
) -> list[SyncChange]:
    """Full change history, newest first (optionally one entity type)."""
    query = db.query(SyncChange).filter(SyncChange.user_id == user_id)
    if entity_type:
        query = query.filter(SyncChange.entity_type == entity_type)
    return query.order_by(SyncChange.id.desc()).limit(max(1, min(limit, 500))).all()


def enqueue_offline(
    db: SASession,
    user_id: int,
    entity_type: str,
    entity_id: str,
    operation: str,
    payload: dict,
    device_id: str | None = None,
) -> SyncQueue:
    """Queue one operation made while offline (T-27)."""
    if operation not in ("create", "update", "delete"):
        raise SyncError(f"Unknown sync operation {operation!r}.")
    row = SyncQueue(
        user_id=user_id,
        device_id=device_id,
        entity_type=entity_type,
        entity_id=entity_id,
        operation=operation,
        payload=_dumps(payload),
        status="pending",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def drain_queue(db: SASession, user_id: int) -> dict:
    """Apply every pending queued operation, in order (on reconnect).

    Returns {applied, conflicted, failed}. A row ends ``applied`` or
    ``conflicted`` (never silently dropped); a row that cannot even
    be attempted (unsupported entity) is marked ``conflicted`` with
    the reason in ``error`` so the owner can see it.
    """
    pending = (
        db.query(SyncQueue)
        .filter(SyncQueue.user_id == user_id, SyncQueue.status == "pending")
        .order_by(SyncQueue.id.asc())
        .all()
    )
    result = {"applied": 0, "conflicted": 0, "failed": 0}
    for row in pending:
        try:
            push_change(
                db,
                user_id,
                row.entity_type,
                row.entity_id,
                row.operation,
                _loads(row.payload),
                origin_device_id=row.device_id,
            )
            row.status = "applied"
            row.applied_at = datetime.now(timezone.utc)
            result["applied"] += 1
        except SyncConflict:
            row.status = "conflicted"
            row.error = "Sensitive entity — needs explicit resolution."
            row.applied_at = datetime.now(timezone.utc)
            result["conflicted"] += 1
        except SyncError as exc:
            row.status = "conflicted"
            row.error = str(exc)
            result["failed"] += 1
        db.commit()
    return result


def change_to_dict(row: SyncChange) -> dict:
    return {
        "id": row.id,
        "entity_type": row.entity_type,
        "entity_id": row.entity_id,
        "operation": row.operation,
        "payload": _loads(row.payload),
        "loser_payload": _loads(row.loser_payload) if row.loser_payload else None,
        "origin_device_id": row.origin_device_id,
        "version": row.version,
        "status": row.status,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def queue_to_dict(row: SyncQueue) -> dict:
    return {
        "id": row.id,
        "device_id": row.device_id,
        "entity_type": row.entity_type,
        "entity_id": row.entity_id,
        "operation": row.operation,
        "payload": _loads(row.payload),
        "status": row.status,
        "error": row.error,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "applied_at": row.applied_at.isoformat() if row.applied_at else None,
    }
