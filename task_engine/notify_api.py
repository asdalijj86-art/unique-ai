"""Failed-task notifications API (Master Plan 2 v3, Phase 13 —
re-audit List 2 item 74, traceability matrix P1-9d).

A standalone FastAPI router over ``task_engine/notifications.py``.
It is deliberately NOT imported by ``backend/main.py`` yet: this
package must not import the app (the app imports the task engine),
so the coordinator mounts it with the snippet at the bottom of this
docstring. Until then the store functions are usable directly and
are covered by ``tests/test_phase13_task_notifications.py``.

Mount (in ``backend/main.py``, inside ``create_app()``, after the
``FastAPI`` app is created)::

    from task_engine.notify_api import router as task_notifications_router
    app.include_router(task_notifications_router)

Auth mirrors ``backend/main.py::_current_user`` exactly (bearer
token → :func:`security.auth.get_user_from_token`); the ``get_db``
dependency is the same function object ``backend/main.py`` uses
(``database.session.get_db``), so the test client's dependency
override for it applies here too.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session as SASession

from database.models import User
from database.session import get_db
from security.auth import get_user_from_token
from task_engine.notifications import (
    NotificationNotFound,
    get_notification,
    list_notifications,
    mark_notification_read,
    notification_to_dict,
    unread_count,
)

router = APIRouter(prefix="/api/v1/task-notifications", tags=["task-notifications"])


def _current_user(
    request: Request,
    authorization: str | None = Header(default=None),
    db: SASession = Depends(get_db),
) -> User:
    """Bearer-token auth, mirroring backend/main.py::_current_user."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token.",
        )
    token = authorization[7:].strip()
    user = get_user_from_token(db, token)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session.",
        )
    return user


@router.get("", response_model=None)
def list_task_notifications(
    unread_only: bool = False,
    limit: int = 50,
    user: User = Depends(_current_user),
    db: SASession = Depends(get_db),
) -> dict:
    """The user's failed-task notifications, newest first."""
    rows = list_notifications(
        db, user.id, unread_only=unread_only, limit=limit
    )
    return {
        "notifications": [notification_to_dict(row) for row in rows],
        "unread_count": unread_count(db, user.id),
    }


@router.get("/{notification_id}", response_model=None)
def get_task_notification(
    notification_id: int,
    user: User = Depends(_current_user),
    db: SASession = Depends(get_db),
) -> dict:
    """One notification, or 404 when it does not exist (for this user)."""
    row = get_notification(db, user.id, notification_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Task notification {notification_id} not found.",
        )
    return notification_to_dict(row)


@router.post("/{notification_id}/read", response_model=None)
def read_task_notification(
    notification_id: int,
    user: User = Depends(_current_user),
    db: SASession = Depends(get_db),
) -> dict:
    """Mark one notification read."""
    try:
        row = mark_notification_read(db, user.id, notification_id)
    except NotificationNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    return notification_to_dict(row)
