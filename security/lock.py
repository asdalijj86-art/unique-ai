"""Master Lock / global emergency stop (Master Plan 1, Phase 13, plan §12).

One owner-only action stops everything:

- all seven agent workspaces are closed,
- the task engine starts no new task,
- the app enters a LOCKED state in which every mutating API refuses
  with HTTP 423 until the owner unlocks it again.

The locked state is stored in the ``preferences`` table (keys
``security.locked``, ``security.locked_at``, ``security.locked_by``)
so it survives a backend restart — a restart must never silently
unlock the app. Reads (dashboard status, audit trail, backup
download) still work while locked; the only mutating calls allowed
while locked are ``emergency-stop`` itself (re-asserting the lock)
and ``unlock`` (plus logout, which only ends a session).

Locking and unlocking are both audited.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session as SASession

from database.models import Preference
from security.audit import write_audit_log

KEY_LOCKED = "security.locked"
KEY_LOCKED_AT = "security.locked_at"
KEY_LOCKED_BY = "security.locked_by"

AUDIT_EMERGENCY_STOP = "security.emergency_stop"
AUDIT_UNLOCK = "security.unlocked"


class AppLockedError(ValueError):
    """Raised when an action is attempted while the Master Lock is on."""


def is_locked(db: SASession, user_id: int) -> bool:
    """True when the owner has locked the app (Master Lock on)."""
    row = (
        db.query(Preference)
        .filter(Preference.user_id == user_id, Preference.key == KEY_LOCKED)
        .first()
    )
    return row is not None and (row.value or "").strip().lower() == "true"


def lock_state(db: SASession, user_id: int) -> dict:
    """The full lock state for the dashboard / status endpoints."""
    prefs = {
        row.key: row.value
        for row in db.query(Preference)
        .filter(
            Preference.user_id == user_id,
            Preference.key.in_([KEY_LOCKED, KEY_LOCKED_AT, KEY_LOCKED_BY]),
        )
        .all()
    }
    locked = (prefs.get(KEY_LOCKED, "") or "").strip().lower() == "true"
    return {
        "locked": locked,
        "locked_at": prefs.get(KEY_LOCKED_AT) or None,
        "locked_by": prefs.get(KEY_LOCKED_BY) or None,
    }


def _set_pref(db: SASession, user_id: int, key: str, value: str) -> None:
    row = (
        db.query(Preference)
        .filter(Preference.user_id == user_id, Preference.key == key)
        .first()
    )
    if row is None:
        db.add(Preference(user_id=user_id, key=key, value=value))
    else:
        row.value = value


def lock_app(
    db: SASession,
    user_id: int,
    locked_by: str,
    ip_address: str | None = None,
) -> dict:
    """Engage the Master Lock. Idempotent — locking an already-locked
    app is a no-op that still returns the locked state (and is still
    audited, so a re-asserted stop is visible in the trail)."""
    now = datetime.now(timezone.utc).isoformat()
    _set_pref(db, user_id, KEY_LOCKED, "true")
    _set_pref(db, user_id, KEY_LOCKED_AT, now)
    _set_pref(db, user_id, KEY_LOCKED_BY, locked_by)
    db.commit()
    write_audit_log(
        db,
        AUDIT_EMERGENCY_STOP,
        user_id=user_id,
        detail=(
            f"Master Lock engaged by {locked_by}: all agent sessions "
            "stopped, workspaces closed, mutating APIs locked."
        ),
        ip_address=ip_address,
    )
    return lock_state(db, user_id)


def unlock_app(
    db: SASession,
    user_id: int,
    unlocked_by: str,
    ip_address: str | None = None,
) -> dict:
    """Release the Master Lock. Audited; returns the unlocked state."""
    _set_pref(db, user_id, KEY_LOCKED, "false")
    _set_pref(db, user_id, KEY_LOCKED_AT, "")
    _set_pref(db, user_id, KEY_LOCKED_BY, "")
    db.commit()
    write_audit_log(
        db,
        AUDIT_UNLOCK,
        user_id=user_id,
        detail=f"Master Lock released by {unlocked_by}: service restored.",
        ip_address=ip_address,
    )
    return lock_state(db, user_id)


def require_unlocked(db: SASession, user_id: int) -> None:
    """Raise AppLockedError when the Master Lock is on (service-level
    enforcement for the task engine and agent service)."""
    if is_locked(db, user_id):
        raise AppLockedError(
            "UNIQUE AI is locked (Master Lock). Unlock it from the "
            "Security panel before starting new work."
        )
