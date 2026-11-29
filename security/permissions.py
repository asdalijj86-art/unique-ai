"""Individual agent permissions (Master Plan 1, Phase 13, plan §12).

Every agent can do everything by default (plan §3: names are
specialties, not restrictions). The owner may revoke individual
permissions per agent; a revoked permission is enforced at the point
of action — the task engine, the workspace navigate/search routes and
the integrations draft/confirm routes refuse with 403 and write an
audit row (``security.permission_denied``).

Permission set
--------------
- ``browse`` — open pages and search the web in the agent's workspace.
- ``send_publish`` — send or publish through an integration
  (social media, messages, email — always behind draft → confirm).
- ``files`` — read/write the owner's files and memory (document work,
  memory create/edit/delete).
- ``integrations`` — use an integration at all (read, draft, confirm).
- ``voice`` — speak / use the voice conversation system.
- ``tasks`` — run agent tasks (coding, data analysis, scheduling work).

Capabilities (``agents/roster.py``) map onto permissions so the task
engine can enforce them per subtask:

- ``research`` / ``web_search`` → ``browse``
- ``social_media`` → ``send_publish``
- ``files_documents`` → ``files``
- ``coding`` / ``data_analysis`` / ``scheduling`` → ``tasks``

Storage: one ``agent_permissions`` row per (user, agent, permission).
A missing row means GRANTED (the default). Only the owner can change
permissions, and only through the owner-only API — there is no code
path by which an agent context can reach the permission endpoints
(see ``backend/main.py``: agent-context requests to any
``/api/security/*`` endpoint are refused with 403).
"""

from __future__ import annotations

from sqlalchemy.orm import Session as SASession

from database.models import AgentPermission
from security.audit import write_audit_log

PERMISSIONS: tuple[str, ...] = (
    "browse",
    "send_publish",
    "files",
    "integrations",
    "voice",
    "tasks",
)

PERMISSION_LABELS: dict[str, str] = {
    "browse": "Browse the web",
    "send_publish": "Send / publish",
    "files": "Files and memory",
    "integrations": "Use integrations",
    "voice": "Voice",
    "tasks": "Run agent tasks",
}

PERMISSION_DESCRIPTIONS: dict[str, str] = {
    "browse": "Open pages and search the web in the agent's own workspace.",
    "send_publish": "Send or publish through an integration (always behind draft → confirm).",
    "files": "Read and write the owner's files and memory (documents, notes).",
    "integrations": "Use an integration at all — read, draft and confirm.",
    "voice": "Speak and use the voice conversation system.",
    "tasks": "Run agent tasks — coding, data analysis and scheduling work.",
}

CAPABILITY_PERMISSION: dict[str, str] = {
    "research": "browse",
    "web_search": "browse",
    "social_media": "send_publish",
    "files_documents": "files",
    "coding": "tasks",
    "data_analysis": "tasks",
    "scheduling": "tasks",
}

AUDIT_PERMISSIONS_CHANGED = "security.permissions_changed"
AUDIT_PERMISSION_DENIED = "security.permission_denied"


class PermissionError(ValueError):
    """A permission operation failed (message is safe to show)."""


class PermissionValidationError(PermissionError):
    """Unknown agent, unknown permission, or a bad value."""


def validate_agent(agent_name: str) -> str:
    """Normalised agent name, or raises PermissionValidationError."""
    # Local import: a top-level ``from agents.roster import …`` would
    # run ``agents/__init__.py`` (which imports ``agents.service``,
    # which imports this module) — a circular import that breaks any
    # standalone import of ``security.backup`` (e.g. the backup CLI).
    # By call time both packages are fully loaded.
    from agents.roster import AGENT_NAMES, is_valid_agent

    name = (agent_name or "").strip().upper()
    if not is_valid_agent(name):
        raise PermissionValidationError(
            f"Unknown agent {agent_name!r}. Agents: {', '.join(AGENT_NAMES)}."
        )
    return name


def validate_permission(permission: str) -> str:
    """Normalised permission name, or raises PermissionValidationError."""
    name = (permission or "").strip().lower()
    if name not in PERMISSIONS:
        raise PermissionValidationError(
            f"Unknown permission {name!r}. Permissions: {', '.join(PERMISSIONS)}."
        )
    return name


def permission_for_capability(capability: str) -> str:
    """The permission a capability needs, or raises PermissionValidationError."""
    key = (capability or "").strip().lower()
    try:
        return CAPABILITY_PERMISSION[key]
    except KeyError as exc:
        raise PermissionValidationError(f"Unknown capability {key!r}.") from exc


def get_permissions(db: SASession, user_id: int) -> dict[str, dict[str, bool]]:
    """All seven agents × all permissions, with the default (granted)
    filled in for every permission that has no stored row."""
    # Local import — see validate_agent: avoids the circular import
    # through ``agents/__init__.py`` → ``agents.service``.
    from agents.roster import AGENT_NAMES

    out = {agent: {perm: True for perm in PERMISSIONS} for agent in AGENT_NAMES}
    rows = (
        db.query(AgentPermission)
        .filter(AgentPermission.user_id == user_id)
        .all()
    )
    for row in rows:
        if row.agent_name in out and row.permission in out[row.agent_name]:
            out[row.agent_name][row.permission] = bool(row.granted)
    return out


def get_agent_permissions(db: SASession, user_id: int, agent_name: str) -> dict[str, bool]:
    """One agent's permissions (defaults filled in)."""
    return get_permissions(db, user_id)[validate_agent(agent_name)]


def has_permission(db: SASession, user_id: int, agent_name: str, permission: str) -> bool:
    """True when the agent holds ``permission`` (default: granted)."""
    agent = validate_agent(agent_name)
    perm = validate_permission(permission)
    row = (
        db.query(AgentPermission)
        .filter(
            AgentPermission.user_id == user_id,
            AgentPermission.agent_name == agent,
            AgentPermission.permission == perm,
        )
        .first()
    )
    return True if row is None else bool(row.granted)


def set_agent_permissions(
    db: SASession,
    user_id: int,
    agent_name: str,
    permissions: dict[str, bool],
    ip_address: str | None = None,
) -> dict[str, bool]:
    """Owner-only: set one agent's permissions.

    ``permissions`` maps permission name → granted. Every key must be a
    known permission and every value a real boolean; unknown keys or
    non-boolean values are refused and NOTHING is changed. The change
    is audited (``security.permissions_changed``) naming what changed.
    Returns the agent's full permission map afterwards.
    """
    agent = validate_agent(agent_name)
    if not isinstance(permissions, dict) or not permissions:
        raise PermissionValidationError(
            "Provide a 'permissions' object mapping permission names to true/false."
        )
    validated: dict[str, bool] = {}
    for key, value in permissions.items():
        perm = validate_permission(key)
        if not isinstance(value, bool):
            raise PermissionValidationError(
                f"Permission {perm!r} must be true or false, not {value!r}."
            )
        validated[perm] = value
    before = get_agent_permissions(db, user_id, agent)
    changed = [p for p, v in validated.items() if before.get(p) != v]
    for perm, granted in validated.items():
        row = (
            db.query(AgentPermission)
            .filter(
                AgentPermission.user_id == user_id,
                AgentPermission.agent_name == agent,
                AgentPermission.permission == perm,
            )
            .first()
        )
        if row is None:
            row = AgentPermission(
                user_id=user_id, agent_name=agent, permission=perm, granted=granted
            )
            db.add(row)
        else:
            row.granted = granted
    db.commit()
    write_audit_log(
        db,
        AUDIT_PERMISSIONS_CHANGED,
        user_id=user_id,
        detail=(
            f"Permissions for {agent} changed: "
            + (
                ", ".join(f"{p}={'granted' if validated[p] else 'revoked'}" for p in changed)
                if changed
                else "no change"
            )
            + "."
        ),
        ip_address=ip_address,
    )
    return get_agent_permissions(db, user_id, agent)


def deny_audit(db: SASession, user_id: int, agent_name: str, permission: str, action: str) -> None:
    """Write the audit row for a refused action (best-effort: never
    raises — a logging failure must not mask the refusal itself)."""
    try:
        write_audit_log(
            db,
            AUDIT_PERMISSION_DENIED,
            user_id=user_id,
            detail=(
                f"Agent {agent_name} was refused {action}: "
                f"permission {permission!r} is revoked."
            ),
        )
    except Exception:
        pass
