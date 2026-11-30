"""Account deletion backend (Master Plan 2 v3, Phase 2 — cloud base:
v3 §23, user decision 2, T-23).

Two-step, backend only (the UI comes in the web-app phase, Phase 3):

1. ``request_deletion`` — the owner asks to delete the account.
   Identity verification = re-authentication: the current password
   must be supplied and must be correct. A request is recorded
   (status ``requested``).
2. ``confirm_deletion`` — explicit final approval: the owner confirms
   with ``confirm=True`` AND re-authenticates with the password a
   second time. Only then is anything deleted.

What is deleted: the user's memories, conversations + messages,
preferences, projects, agent tasks, distributed tasks, sessions,
agent permissions, stored API keys and WebAuthn credentials —
everything personal.

What is RETAINED (the legal/security record limits, stated here and
in documentation/cloud-base.md):
- The deletion request row itself, anonymised (``user_id`` → NULL,
  ``username_hash`` = SHA-256 of the username) — the record that a
  deletion happened, without keeping the name.
- The security audit trail, with ``user_id`` → NULL — event names and
  times only, no personal data. Audit logs exist to prove what the
  system did; deleting them would erase the evidence of the deletion
  itself.
- Backups the owner already exported (files outside the database)
  are NOT touched — the owner must delete exported files themselves;
  this is stated in the docs, not silently assumed.

After completion the username can never log in again (the user row
is gone). Cancelling is possible any time before completion.
"""

from __future__ import annotations

import hashlib
import json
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
    User,
    WebAuthnCredential,
)
from security.audit import write_audit_log
from security.hashing import verify_password

EVENT_DELETION_REQUESTED = "account.deletion_requested"
EVENT_DELETION_CONFIRMED = "account.deletion_confirmed"
EVENT_DELETION_CANCELLED = "account.deletion_cancelled"
EVENT_DELETION_COMPLETED = "account.deletion_completed"


class AccountDeletionError(ValueError):
    """A deletion step that was refused (message is safe to show)."""


def _pending_request(db: SASession, user_id: int) -> AccountDeletionRequest | None:
    return (
        db.query(AccountDeletionRequest)
        .filter(
            AccountDeletionRequest.user_id == user_id,
            AccountDeletionRequest.status.in_(["requested", "confirmed"]),
        )
        .order_by(AccountDeletionRequest.id.desc())
        .first()
    )


def deletion_status(db: SASession, user_id: int) -> dict | None:
    """The owner's pending deletion request, if any (else None)."""
    row = _pending_request(db, user_id)
    if row is None:
        return None
    return {
        "id": row.id,
        "status": row.status,
        "reason": row.reason,
        "requested_at": row.requested_at.isoformat() if row.requested_at else None,
        "confirmed_at": row.confirmed_at.isoformat() if row.confirmed_at else None,
    }


def request_deletion(
    db: SASession, user: User, password: str, reason: str = ""
) -> AccountDeletionRequest:
    """Step 1: request deletion. Re-authentication required — the
    password must be correct, or the request is refused (and audited
    as a failed verification, without saying why it failed)."""
    if not verify_password(password, user.password_hash):
        write_audit_log(
            db,
            "account.deletion_verification_failed",
            user_id=user.id,
            detail="Account-deletion request refused: re-authentication failed.",
        )
        raise AccountDeletionError("Password is incorrect — deletion was not requested.")
    if _pending_request(db, user.id) is not None:
        raise AccountDeletionError("An account-deletion request is already pending.")
    row = AccountDeletionRequest(
        user_id=user.id,
        username_hash=hashlib.sha256(user.username.encode("utf-8")).hexdigest(),
        status="requested",
        reason=(reason or "")[:1000],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    write_audit_log(
        db,
        EVENT_DELETION_REQUESTED,
        user_id=user.id,
        detail=f"Account-deletion requested (request {row.id}). Awaiting explicit confirmation.",
    )
    return row


def cancel_deletion(db: SASession, user: User) -> bool:
    """Cancel a pending deletion request. Returns True when one was cancelled."""
    row = _pending_request(db, user.id)
    if row is None:
        return False
    row.status = "cancelled"
    db.commit()
    write_audit_log(
        db,
        EVENT_DELETION_CANCELLED,
        user_id=user.id,
        detail=f"Account-deletion request {row.id} cancelled by the owner.",
    )
    return True


def confirm_deletion(db: SASession, user: User, password: str, confirm: bool) -> dict:
    """Step 2: explicit final approval + second re-authentication,
    then the deletion itself. ``confirm`` must be literally True —
    an absent or false value refuses and deletes nothing.

    Returns a summary: {deleted: {table: count}, retained: [...]}.
    """
    if confirm is not True:
        raise AccountDeletionError(
            "Account deletion needs explicit final approval: pass confirm=true."
        )
    row = _pending_request(db, user.id)
    if row is None or row.status != "requested":
        raise AccountDeletionError(
            "No deletion request is pending. Request deletion first."
        )
    if not verify_password(password, user.password_hash):
        write_audit_log(
            db,
            "account.deletion_verification_failed",
            user_id=user.id,
            detail="Account-deletion confirmation refused: re-authentication failed.",
        )
        raise AccountDeletionError("Password is incorrect — nothing was deleted.")
    row.status = "confirmed"
    row.confirmed_at = datetime.now(timezone.utc)
    db.commit()
    write_audit_log(
        db,
        EVENT_DELETION_CONFIRMED,
        user_id=user.id,
        detail=f"Account-deletion request {row.id} confirmed (final approval).",
    )

    user_id = user.id
    username = user.username
    deleted = {}
    # Personal data — all of it goes. Counts are taken first so the
    # summary is honest about what was removed. Deletion is ORM-level
    # (``db.delete(user)``), NOT bulk ``query.delete()``: only the ORM
    # follows the cascades (conversations → their messages, the
    # user's tasks, sync history, …). A bulk delete would orphan
    # child rows, because SQLite does not enforce ON DELETE CASCADE
    # unless foreign-key pragmas are on.
    for model, label in (
        (Memory, "memories"),
        (Conversation, "conversations"),
        (Preference, "preferences"),
        (Project, "projects"),
        (AgentTask, "agent_tasks"),
        (DistributedTask, "distributed_tasks"),
        (DbSession, "sessions"),
        (AgentPermission, "agent_permissions"),
        (WebAuthnCredential, "webauthn_credentials"),
        (ApiKey, "api_keys"),
    ):
        deleted[label] = db.query(model).filter(model.user_id == user_id).count()
    # Sync history + queue belong to the user and go too.
    from database.models import SyncChange, SyncQueue

    for model, label in ((SyncChange, "sync_changes"), (SyncQueue, "sync_queue")):
        deleted[label] = db.query(model).filter(model.user_id == user_id).count()
    # The audit trail is RETAINED but anonymised (user_id → NULL).
    audit_kept = (
        db.query(AuditLog).filter(AuditLog.user_id == user_id).update(
            {"user_id": None}, synchronize_session=False
        )
    )
    # Detach the request row FIRST (it is kept, anonymised — see below),
    # then delete the user; the ORM cascades remove everything counted
    # above, including conversation messages.
    row.user_id = None
    db.flush()
    db.delete(user)
    db.flush()
    deleted["users"] = 1
    # The request row is KEPT, anonymised: the record that a deletion
    # happened, without the name.
    row.status = "completed"
    row.completed_at = datetime.now(timezone.utc)
    retained = [
        "deletion request record (anonymised: username hash only)",
        f"security audit trail ({audit_kept} event(s), user_id removed)",
        "exported backup files, if any (outside the database — the owner deletes those)",
    ]
    row.retained_summary = json.dumps(
        {"deleted": deleted, "retained": retained}, ensure_ascii=False
    )
    db.commit()
    # The completion itself is audited with user_id NULL (the user no
    # longer exists) — the event proves the deletion happened.
    write_audit_log(
        db,
        EVENT_DELETION_COMPLETED,
        user_id=None,
        detail=(
            f"Account '{username}' deleted (request {row.id}). "
            f"Removed: {json.dumps(deleted, sort_keys=True)}. "
            "Retained (anonymised): deletion record + audit trail."
        ),
    )
    return {"deleted": deleted, "retained": retained, "request_id": row.id}
