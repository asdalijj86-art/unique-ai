"""Active-persona persistence (Master Plan 1, Phase 4, plan §2).

Which persona is active is a per-user preference, stored in the Phase 2
``preferences`` table under the key ``active_persona`` (unique per user).
Switching only changes that one preference row — conversations, messages
and agent tasks are never touched, so switching is lossless by
construction. The default is UNICA when no preference exists yet.
"""

from __future__ import annotations

from sqlalchemy.orm import Session as SASession

from database.models import Preference
from personalities.definitions import DEFAULT_PERSONA, normalize_persona

ACTIVE_PERSONA_KEY = "active_persona"


def get_active_persona(db: SASession, user_id: int) -> str:
    """The user's active persona name (``"unique"`` / ``"unica"``).

    Returns the default (UNICA) when the user has never switched.
    A stored value that no longer names a persona (defensive only —
    ``set_active_persona`` validates) falls back to the default too.
    """
    row = (
        db.query(Preference)
        .filter(
            Preference.user_id == user_id,
            Preference.key == ACTIVE_PERSONA_KEY,
        )
        .first()
    )
    if row is None:
        return DEFAULT_PERSONA
    value = (row.value or "").strip().lower()
    return value if value in ("unique", "unica") else DEFAULT_PERSONA


def set_active_persona(db: SASession, user_id: int, persona_name: str) -> str:
    """Switch the user's active persona. Returns the normalized name.

    Raises ValueError for an unknown persona name. Only the preference
    row is written — nothing else in the database changes.
    """
    name = normalize_persona(persona_name)
    row = (
        db.query(Preference)
        .filter(
            Preference.user_id == user_id,
            Preference.key == ACTIVE_PERSONA_KEY,
        )
        .first()
    )
    if row is None:
        row = Preference(user_id=user_id, key=ACTIVE_PERSONA_KEY, value=name)
        db.add(row)
    else:
        row.value = name
    db.commit()
    return name
