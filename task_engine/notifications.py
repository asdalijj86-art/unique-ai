"""Failed-task user notifications (Master Plan 2 v3, Phase 13 —
re-audit List 2 item 74, traceability matrix P1-9d).

Until Phase 13 a failed subtask left only an ``audit_logs`` row
(``task_engine.subtask_fail``) — error reports were saved-only and
the user was never told. This module is the user-facing record: on a
subtask's final failure and on a distributed task finishing
``failed`` / ``partially_failed``, the engine (see
``task_engine/engine.py``) creates a ``TaskNotification`` row
(DB-backed, in the ``task_notifications`` table) carrying the task
id, the subtask, the reason and the timestamp. The user reads them
through :func:`list_notifications` or the API router in
``task_engine/notify_api.py`` (mount it in ``backend/main.py`` —
this package must not import the app).

A notification is created exactly once per failure: a first-attempt
failure that is then retried is NOT notified (the retry may still
succeed); only the final failure — both attempts failed, or a step
skipped because its dependency failed — notifies. A notification
failure never masks the task failure itself: the engine calls these
helpers after the task rows are already committed.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session as SASession

from database.models import AgentTask, DistributedTask, TaskNotification
from security.audit import write_audit_log

AUDIT_TASK_NOTIFY = "task_engine.notify_failed"

KIND_SUBTASK_FAILED = "subtask_failed"
KIND_TASK_FAILED = "task_failed"

MAX_REASON_CHARS = 2000


class NotificationNotFound(ValueError):
    """The requested notification does not exist (for this user)."""


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def notification_to_dict(row: TaskNotification) -> dict:
    """Public shape of one notification."""
    return {
        "id": row.id,
        "kind": row.kind,
        "distributed_task_id": row.distributed_task_id,
        "subtask_id": row.subtask_id,
        "agent_name": row.agent_name,
        "title": row.title,
        "reason": row.reason,
        "status": row.status,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def create_notification(
    db: SASession,
    user_id: int,
    *,
    kind: str,
    title: str,
    reason: str,
    distributed_task_id: int | None = None,
    subtask_id: int | None = None,
    agent_name: str | None = None,
) -> TaskNotification:
    """Create one notification row (unread) and audit it.

    Returns the created row. ``reason`` is capped at
    :data:`MAX_REASON_CHARS` — the full failure text stays on the
    task/subtask row it came from.
    """
    if kind not in (KIND_SUBTASK_FAILED, KIND_TASK_FAILED):
        raise ValueError(
            f"kind must be {KIND_SUBTASK_FAILED!r} or {KIND_TASK_FAILED!r}."
        )
    row = TaskNotification(
        user_id=user_id,
        distributed_task_id=distributed_task_id,
        subtask_id=subtask_id,
        kind=kind,
        agent_name=agent_name,
        title=(title or "").strip(),
        reason=(reason or "").strip()[:MAX_REASON_CHARS],
        status="unread",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    write_audit_log(
        db,
        AUDIT_TASK_NOTIFY,
        user_id=user_id,
        detail=(
            f"Notification {row.id} ({kind}) for distributed task "
            f"{distributed_task_id}: {row.title}"
        ),
    )
    return row


def notify_subtask_failure(
    db: SASession,
    user_id: int,
    subtask: AgentTask,
    reason: str | None = None,
) -> TaskNotification:
    """Notify the user that one subtask finally failed.

    Call this only on the FINAL failure (both attempts failed, or the
    step was skipped because a dependency failed) — never on a
    first-attempt failure that is about to be retried.
    """
    return create_notification(
        db,
        user_id,
        kind=KIND_SUBTASK_FAILED,
        title=subtask.title,
        reason=reason if reason is not None else (subtask.result or ""),
        distributed_task_id=subtask.distributed_task_id,
        subtask_id=subtask.id,
        agent_name=subtask.agent_name,
    )


def notify_task_failure(
    db: SASession,
    user_id: int,
    task: DistributedTask,
    failed_subtasks: list[AgentTask] | None = None,
) -> TaskNotification:
    """Notify the user that a whole distributed task finished failed
    (or partially failed).

    The reason names how many subtasks failed and which ones, so the
    user sees the scale of the failure at a glance; the per-subtask
    notifications carry the individual reasons.
    """
    failed = list(failed_subtasks or [])
    names = ", ".join(f"{row.agent_name}: {row.title}" for row in failed)
    reason = (
        f"Distributed task {task.id} finished with status "
        f"{task.status!r}: {len(failed)} subtask(s) failed."
    )
    if names:
        reason += f" Failed: {names}."
    return create_notification(
        db,
        user_id,
        kind=KIND_TASK_FAILED,
        title=task.request,
        reason=reason,
        distributed_task_id=task.id,
        subtask_id=None,
        agent_name=None,
    )


def list_notifications(
    db: SASession,
    user_id: int,
    unread_only: bool = False,
    limit: int = 50,
) -> list[TaskNotification]:
    """The user's notifications, newest first."""
    query = db.query(TaskNotification).filter(
        TaskNotification.user_id == user_id
    )
    if unread_only:
        query = query.filter(TaskNotification.status == "unread")
    return (
        query.order_by(
            TaskNotification.created_at.desc(), TaskNotification.id.desc()
        )
        .limit(max(1, min(limit, 200)))
        .all()
    )


def unread_count(db: SASession, user_id: int) -> int:
    """How many of the user's notifications are still unread."""
    return (
        db.query(TaskNotification)
        .filter(
            TaskNotification.user_id == user_id,
            TaskNotification.status == "unread",
        )
        .count()
    )


def get_notification(
    db: SASession, user_id: int, notification_id: int
) -> TaskNotification | None:
    """One notification, or None when it does not exist (for this user)."""
    return (
        db.query(TaskNotification)
        .filter(
            TaskNotification.id == notification_id,
            TaskNotification.user_id == user_id,
        )
        .first()
    )


def mark_notification_read(
    db: SASession, user_id: int, notification_id: int
) -> TaskNotification:
    """Mark one notification read. Raises :class:`NotificationNotFound`
    when it does not exist (for this user). Already-read stays read."""
    row = get_notification(db, user_id, notification_id)
    if row is None:
        raise NotificationNotFound(
            f"Task notification {notification_id} not found."
        )
    if row.status != "read":
        row.status = "read"
        db.commit()
        db.refresh(row)
    return row
