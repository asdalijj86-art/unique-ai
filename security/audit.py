"""Audit logging for UNIQUE AI (Master Plan 1, Phase 2, plan §12).

Every security-relevant event is written to the ``audit_logs`` table:
registration, login success/failure, logout, and (in later phases)
emergency stop, permission changes, and backup/restore events.
"""

from __future__ import annotations

from sqlalchemy.orm import Session as SASession

from database.models import AuditLog


def write_audit_log(
    db: SASession,
    event: str,
    user_id: int | None = None,
    detail: str = "",
    ip_address: str | None = None,
) -> AuditLog:
    """Write one audit row and commit it. Returns the created row."""
    entry = AuditLog(user_id=user_id, event=event, detail=detail, ip_address=ip_address)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry
