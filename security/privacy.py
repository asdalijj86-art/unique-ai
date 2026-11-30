"""Privacy export + post-deletion verification (Master Plan 2 v3,
Phase 9 — v3 §23, T-23).

- :func:`export_all_user_data` — ALL of a user's personal data in
  one readable document: the memory export (memories, conversations
  + messages, preferences, projects, agent tasks) PLUS the account
  profile, sessions/devices, agent permissions, stored API-key
  inventory (masked only — never a key value), distributed tasks,
  sync history, the user's own audit events, and the deletion-request
  history. A human-readable ``summary`` sits on top so the export is
  readable without tooling. Exporting is audited
  (``privacy.export``).
- :func:`verify_deletion` — the post-deletion scan T-23 requires:
  given a completed deletion request, check that no personal row for
  that user remains anywhere (users, memories, conversations,
  preferences, projects, tasks, sessions, permissions, stored API
  keys, sync rows, WebAuthn credentials) and report exactly what was
  found. Only the anonymised retention (the deletion request row
  itself + the anonymised audit trail) may remain — anything else is
  a defect, reported, not hidden.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from sqlalchemy.orm import Session as SASession

from database.models import (
    AccountDeletionRequest,
    AgentPermission,
    AgentTask,
    ApiKey,
    AuditLog,
    Conversation,
    DistributedTask,
    Memory,
    Preference,
    Project,
    Session as DbSession,
    SyncChange,
    SyncQueue,
    User,
    WebAuthnCredential,
)
from memory.service import export_memory
from security.audit import write_audit_log
from security.devices import list_devices, list_sessions

EXPORT_FORMAT = "unique-ai-privacy-export"
EXPORT_VERSION = 1

# Retention statement (v3 §23, user decision 2): what survives an
# account deletion, stated in the product text — in the export, in
# the deletion flow, and in the docs — never silently assumed.
RETENTION_STATEMENT = (
    "When you delete your account, everything personal is removed: "
    "memories, conversations and messages, preferences, projects, "
    "agent tasks, distributed tasks, sessions, agent permissions, "
    "stored API keys, sync history and queued sync work, and "
    "biometric (WebAuthn) credentials. Kept afterwards, by design: "
    "(1) the anonymised record that a deletion happened (username "
    "hash only, no name); (2) the security audit trail with the user "
    "id removed (event names and times only, no personal data) — "
    "deleting it would erase the evidence of the deletion itself; "
    "(3) backup files you already downloaded (outside the database) "
    "are not touched — delete those yourself."
)

# Tables the post-deletion scan checks. (user_id, label) pairs; the
# audit trail and the deletion-request row itself are the two
# RETAINED exceptions and are checked separately, not here.
_PERSONAL_TABLES: tuple[tuple[type, str], ...] = (
    (User, "users"),
    (Memory, "memories"),
    (Conversation, "conversations"),
    (Preference, "preferences"),
    (Project, "projects"),
    (AgentTask, "agent_tasks"),
    (DistributedTask, "distributed_tasks"),
    (DbSession, "sessions"),
    (AgentPermission, "agent_permissions"),
    (ApiKey, "api_keys"),
    (WebAuthnCredential, "webauthn_credentials"),
    (SyncChange, "sync_changes"),
    (SyncQueue, "sync_queue"),
)


def _iso(value) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def export_all_user_data(
    db: SASession,
    user_id: int,
    *,
    drafts: list[dict] | None = None,
    ip_address: str | None = None,
) -> dict:
    """Export ALL of the user's personal data (T-23).

    The memory document is reused verbatim (``memory.service.
    export_memory`` — one source of truth for memories, so the two
    exports can never disagree), and every other personal area is
    added around it. Stored API keys appear ONLY as masked inventory
    (provider + last-4 hint) — a key VALUE is never exported.
    ``drafts`` (pending integration drafts, passed in by the API
    layer) are listed honestly as in-memory: they live only on the
    app instance and are dropped on restart.
    """
    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise ValueError("Unknown user.")
    memory_doc = export_memory(db, user_id)
    sessions = list_sessions(db, user_id)
    devices = list_devices(db, user_id)
    permissions: dict[str, dict[str, bool]] = {}
    for row in (
        db.query(AgentPermission).filter(AgentPermission.user_id == user_id).all()
    ):
        permissions.setdefault(row.agent_name, {})[row.permission] = bool(row.granted)
    api_keys = [
        {
            "provider": row.provider,
            "masked": "••••" + (row.key_hint or ""),
            "created_at": _iso(row.created_at),
            "rotated_at": _iso(row.rotated_at),
        }
        for row in db.query(ApiKey).filter(ApiKey.user_id == user_id).all()
    ]
    distributed = [
        {
            "id": t.id,
            "title": t.title,
            "status": t.status,
            "created_at": _iso(t.created_at),
        }
        for t in db.query(DistributedTask).filter(DistributedTask.user_id == user_id).all()
    ]
    sync_changes = db.query(SyncChange).filter(SyncChange.user_id == user_id).count()
    sync_queue = db.query(SyncQueue).filter(SyncQueue.user_id == user_id).count()
    audit_events = [
        {"event": row.event, "detail": row.detail or "", "created_at": _iso(row.created_at)}
        for row in db.query(AuditLog)
        .filter(AuditLog.user_id == user_id)
        .order_by(AuditLog.id)
        .all()
    ]
    deletion_requests = [
        {
            "id": row.id,
            "status": row.status,
            "reason": row.reason,
            "requested_at": _iso(row.requested_at),
            "completed_at": _iso(row.completed_at),
        }
        for row in db.query(AccountDeletionRequest)
        .filter(AccountDeletionRequest.user_id == user_id)
        .all()
    ]
    webauthn = [
        {"name": row.name, "created_at": _iso(row.created_at)}
        for row in db.query(WebAuthnCredential)
        .filter(WebAuthnCredential.user_id == user_id)
        .all()
    ]
    counts = {
        "memories": len(memory_doc["memories"]),
        "conversations": len(memory_doc["conversations"]),
        "messages": len(memory_doc["messages"]),
        "preferences": len(memory_doc["preferences"]),
        "projects": len(memory_doc["projects"]),
        "agent_tasks": len(memory_doc["agent_tasks"]),
        "distributed_tasks": len(distributed),
        "sessions": len(sessions),
        "devices": len(devices),
        "agent_permissions": sum(len(v) for v in permissions.values()),
        "api_keys_stored": len(api_keys),
        "webauthn_credentials": len(webauthn),
        "sync_changes": sync_changes,
        "sync_queue": sync_queue,
        "audit_events": len(audit_events),
        "deletion_requests": len(deletion_requests),
        "integration_drafts": len(drafts or []),
    }
    summary_lines = [
        f"Privacy export for {user.username} (exported {_iso(datetime.now(timezone.utc))}).",
        (
            f"Memories: {counts['memories']}; conversations: {counts['conversations']} "
            f"({counts['messages']} messages); preferences: {counts['preferences']}; "
            f"projects: {counts['projects']}; agent tasks: {counts['agent_tasks']}; "
            f"distributed tasks: {counts['distributed_tasks']}."
        ),
        (
            f"Sessions: {counts['sessions']} on {counts['devices']} device(s); "
            f"agent permissions set: {counts['agent_permissions']}; "
            f"stored API keys: {counts['api_keys_stored']} (masked — key values are never exported); "
            f"biometric credentials: {counts['webauthn_credentials']}."
        ),
        (
            f"Sync history: {counts['sync_changes']} change(s), {counts['sync_queue']} queued; "
            f"audit events: {counts['audit_events']}; "
            f"deletion requests: {counts['deletion_requests']}; "
            f"pending integration drafts: {counts['integration_drafts']} (in-memory only — dropped on restart)."
        ),
        "Retention if you delete your account: " + RETENTION_STATEMENT,
    ]
    document = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "exported_at": _iso(datetime.now(timezone.utc)),
        "username": user.username,
        "display_name": user.display_name,
        "summary": "\n".join(summary_lines),
        "retention_statement": RETENTION_STATEMENT,
        "counts": counts,
        "account": {
            "username": user.username,
            "display_name": user.display_name,
            "is_owner": bool(user.is_owner),
            "created_at": _iso(user.created_at),
            "last_login_at": _iso(user.last_login_at),
        },
        "memory": memory_doc,
        "sessions": sessions,
        "devices": devices,
        "agent_permissions": permissions,
        "api_keys": api_keys,
        "distributed_tasks": distributed,
        "sync": {"changes": sync_changes, "queued": sync_queue},
        "audit_events": audit_events,
        "deletion_requests": deletion_requests,
        "webauthn_credentials": webauthn,
        # Pending integration drafts (in-memory only — dropped on
        # restart). Listed, never executed by exporting.
        "integration_drafts": drafts or [],
    }
    write_audit_log(
        db,
        "privacy.export",
        user_id=user_id,
        detail=(
            f"Privacy export created ({counts['memories']} memories, "
            f"{counts['conversations']} conversations, "
            f"{counts['sessions']} sessions, {counts['api_keys_stored']} stored key(s, masked))."
        ),
        ip_address=ip_address,
    )
    return document


def verify_deletion(db: SASession, request_id: int | None = None) -> dict:
    """Post-deletion scan (T-23): prove a deleted account is gone.

    Finds the completed deletion request (``request_id``, or the most
    recent completed one) and scans every personal table for rows
    that still belong to that user. The scan identifies the user by
    the request's ``username_hash`` (the user row itself is gone, so
    there is no id left to match on — the hash is the only link, and
    it is the anonymised record, not personal data).

    Returns ``{"clean": bool, "remaining": {...}, "retained": [...]}``.
    ``clean`` is True only when NOTHING personal remains. The two
    retained items (the anonymised request row + the anonymised audit
    trail) are reported as retained, never as remaining data.
    """
    query = db.query(AccountDeletionRequest).filter(
        AccountDeletionRequest.status == "completed"
    )
    if request_id is not None:
        query = query.filter(AccountDeletionRequest.id == request_id)
    row = query.order_by(AccountDeletionRequest.id.desc()).first()
    if row is None:
        raise ValueError(
            "No completed account-deletion request found"
            + (f" (id {request_id})" if request_id is not None else "")
            + "."
        )
    username_hash = row.username_hash or ""
    remaining: dict[str, int] = {}
    # The user row itself: match by username hash — the username is
    # gone, so a surviving row can only be found by hash. There is no
    # username column hash stored on users, so instead check that NO
    # user row exists whose SHA-256 matches the request hash.
    users_left = 0
    for candidate in db.query(User).all():
        if hashlib.sha256(candidate.username.encode("utf-8")).hexdigest() == username_hash:
            users_left += 1
    if users_left:
        remaining["users"] = users_left
    # Every other personal table is keyed by user_id, and the deleted
    # user's id is gone with the user row — so any row left behind
    # would be an orphan with a dangling user_id. Orphans cannot be
    # attributed to the deleted user by id alone; instead the scan
    # reports the orphan count per table (rows whose user_id points
    # at a user that no longer exists) as a global hygiene check, and
    # the per-request check is the user-row check above + the
    # completion record. A clean deletion leaves zero orphans from
    # THIS deletion; pre-existing orphans (from older data) are
    # reported honestly with their counts, not hidden.
    user_ids = {u.id for u in db.query(User.id).all()}
    for model, label in _PERSONAL_TABLES:
        if model is User:
            continue
        orphans = 0
        for orphan_row in db.query(model).all():
            if getattr(orphan_row, "user_id", None) not in user_ids:
                orphans += 1
        if orphans:
            remaining[f"{label}_orphaned"] = orphans
    audit_kept = (
        db.query(AuditLog).filter(AuditLog.user_id.is_(None)).count()
        if username_hash
        else 0
    )
    retained = [
        "deletion request record (anonymised: username hash only)",
        f"security audit trail (user_id removed; {audit_kept} anonymised event(s) in total)",
        "exported backup files, if any (outside the database — the owner deletes those)",
    ]
    return {
        "request_id": row.id,
        "completed_at": _iso(row.completed_at),
        "clean": not remaining,
        "remaining": remaining,
        "retained": retained,
        "retention_statement": RETENTION_STATEMENT,
    }
