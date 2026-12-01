"""SQLAlchemy models for UNIQUE AI (Master Plan 1, Phase 2, plan §9).

SQLite is the first database; every model uses plain SQLAlchemy types with
no SQLite-only features, so the same models work against PostgreSQL later
by changing only ``DATABASE_URL`` (see ``config/settings.py``).

Tables:
- users — owner / user accounts (passwords stored as argon2id hashes only)
- sessions — server-side login sessions (only a SHA-256 hash of the token
  is stored; the raw token is shown to the client once, at login)
- memories — short-term and long-term memory, per persona (UNIQUE / UNICA)
- conversations + conversation_messages — chat history
- preferences — per-user key/value preferences
- projects — user projects / saved work
- agent_tasks — work assigned to the seven agents (ORION, NOVA, PIXEL,
  ATLAS, NEXUS, QUANTUM, CHRONOS)
- distributed_tasks — Phase 7 (plan §4): one row per user request handed
  to the task distribution engine; its subtasks are ``agent_tasks`` rows
  linked through ``AgentTask.distributed_task_id``
- audit_logs — security audit trail (auth events, etc.)
- api_keys — Master Plan 2 v3, Phase 9 (§16/§17): one ENCRYPTED API key
  per (owner, provider). The ciphertext is AES-256-GCM (see
  ``security/api_keys.py``); the plaintext key NEVER lives in the
  database, in a log, or in an API response. This is the 16th table —
  the Phase 8 "15-table pin" was a Phase 8 statement about that
  phase's scope (no new table needed then), not a plan rule; Phase 9's
  per-person key store is the feature that needs the table.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class EncryptedMemoryText(TypeDecorator):
    """``Memory.content`` at rest: AES-256-GCM ciphertext in the DB,
    plaintext only in the application layer (security audit fix,
    Defect 1 — see ``security/memory_encryption.py``).

    - ``process_bind_param`` encrypts on every write (fresh random
      nonce per write, so identical plaintexts differ in the DB). A
      value that is already a ciphertext is stored as-is, so a
      re-save never double-encrypts.
    - ``process_result_value`` decrypts on every read. A legacy
      plaintext row (written before the fix, not yet migrated) passes
      through readable — that is the partially-migrated state; the
      migration (``memory/migration.py``) encrypts those rows.
    - A missing/invalid key fails LOUDLY (``MemoryKeyMissingError`` /
      ``MemoryEncryptionError``) — never silent plaintext storage,
      never silently empty data. No memory content or key material is
      ever logged here.
    - The column type stays ``Text`` in the database, so no schema
      migration is needed; only the stored values change.
    - Only ``Memory.content`` uses this type. Conversation messages,
      agent tasks and every other table are out of scope and stay
      plaintext, per the fix spec.
    """

    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        # Local import: a top-level import would be circular
        # (security/__init__ imports security.auth, which imports
        # database.models). By call time the packages are loaded.
        from security.memory_encryption import (
            MemoryEncryptionError,
            encrypt_memory,
            is_encrypted,
        )

        if not isinstance(value, str):
            raise MemoryEncryptionError("Memory content must be a string.")
        if value == "" or is_encrypted(value):
            return value
        return encrypt_memory(value)

    def process_result_value(self, value, dialect):
        if value is None or value == "":
            return value or ""
        from security.memory_encryption import decrypt_memory, is_encrypted

        if not is_encrypted(value):
            return value  # legacy plaintext row, not yet migrated
        return decrypt_memory(value)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    """created_at / updated_at on every table."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    # argon2id hash (or scrypt fallback — see security/hashing.py). Never a
    # plaintext password.
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)
    is_owner: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    sessions: Mapped[list["Session"]] = relationship("Session", back_populates="user", cascade="all, delete-orphan")
    agent_permissions: Mapped[list["AgentPermission"]] = relationship("AgentPermission", back_populates="user", cascade="all, delete-orphan")
    webauthn_credentials: Mapped[list["WebAuthnCredential"]] = relationship("WebAuthnCredential", back_populates="user", cascade="all, delete-orphan")
    memories: Mapped[list["Memory"]] = relationship("Memory", back_populates="user", cascade="all, delete-orphan")
    conversations: Mapped[list["Conversation"]] = relationship("Conversation", back_populates="user", cascade="all, delete-orphan")
    preferences: Mapped[list["Preference"]] = relationship("Preference", back_populates="user", cascade="all, delete-orphan")
    projects: Mapped[list["Project"]] = relationship("Project", back_populates="user", cascade="all, delete-orphan")
    agent_tasks: Mapped[list["AgentTask"]] = relationship("AgentTask", back_populates="user", cascade="all, delete-orphan")
    distributed_tasks: Mapped[list["DistributedTask"]] = relationship("DistributedTask", back_populates="user", cascade="all, delete-orphan")
    audit_logs: Mapped[list["AuditLog"]] = relationship("AuditLog", back_populates="user", cascade="all, delete-orphan")
    # Phase 2 (Master Plan 2 v3, cloud base): sync history + offline
    # queue. Deleted with the user — EXCEPT on account deletion, where
    # the deletion service removes these rows explicitly first.
    sync_changes: Mapped[list["SyncChange"]] = relationship("SyncChange", back_populates="user", cascade="all, delete-orphan")
    sync_queue: Mapped[list["SyncQueue"]] = relationship("SyncQueue", back_populates="user", cascade="all, delete-orphan")
    # Phase 2: account-deletion requests. NO delete cascade — a
    # completed request is kept (anonymised, user_id NULL) as the
    # record that the deletion happened; see
    # security/account_deletion.py for the retention limits.
    deletion_requests: Mapped[list["AccountDeletionRequest"]] = relationship(
        "AccountDeletionRequest", back_populates="user"
    )
    # Phase 9 (Master Plan 2 v3, §16/§17): per-person encrypted API
    # keys. Deleted with the user — account deletion removes the
    # rows (see security/account_deletion.py), so a deleted owner's
    # keys are gone, not orphaned.
    api_keys: Mapped[list["ApiKey"]] = relationship(
        "ApiKey", back_populates="user", cascade="all, delete-orphan"
    )
    # Phase 12 (Master Plan 2 v3, T-29): the persistent background-jobs
    # queue — the v3 home for recurring tasks and the offline task
    # queue (traceability matrix P1-9b/P1-9c). Deleted with the user.
    background_jobs: Mapped[list["BackgroundJob"]] = relationship(
        "BackgroundJob", back_populates="user", cascade="all, delete-orphan"
    )
    # Phase 13 (Master Plan 2 v3, re-audit item 74 / P1-9d): user
    # notifications for failed tasks — the user-facing record that a
    # subtask or a whole distributed task failed, with the reason.
    # Deleted with the user.
    task_notifications: Mapped[list["TaskNotification"]] = relationship(
        "TaskNotification", back_populates="user", cascade="all, delete-orphan"
    )


class Session(Base):
    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # SHA-256 hex digest of the bearer token. The raw token is never stored.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    # Phase 2 (Master Plan 2 v3, cloud base — per-device sessions):
    # which device this session belongs to. ``device_id`` is a
    # client-supplied stable identifier for the device (e.g. a
    # per-device UUID generated by the client); it is NOT a secret and
    # NOT a token — it only groups sessions so the owner can see and
    # revoke one device at a time. NULL = logged in before devices
    # were tracked (shown as "unknown device").
    device_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    device_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship("User", back_populates="sessions")


class Memory(Base, TimestampMixin):
    """Short-term or long-term memory, scoped to a persona (plan §9).

    ``persona`` is ``"unique"``, ``"unica"`` or ``"shared"`` (Phase 5:
    shared rows are visible to both personas); ``kind`` is a long-term
    kind (``note`` / ``learning`` / ``preference`` / ``fact``) or the
    legacy Phase 2 ``"short_term"`` / ``"long_term"``. ``content`` is
    stored AES-256-GCM-encrypted at rest (``EncryptedMemoryText``,
    security audit fix Defect 1): the database holds ciphertext only,
    the application layer always sees plaintext, and legacy plaintext
    rows stay readable until the migration encrypts them. Backups are
    Fernet-encrypted — see memory/service.py.
    """

    __tablename__ = "memories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    persona: Mapped[str] = mapped_column(String(16), nullable=False, default="unica")
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="short_term")
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    content: Mapped[str] = mapped_column(EncryptedMemoryText, nullable=False, default="")
    # Optional link to a project (Phase 5 project memory). NULL = not
    # attached to any project. Added in Phase 5; databases created before
    # it gain the column via the lightweight migration in init_db().
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )

    user: Mapped["User"] = relationship("User", back_populates="memories")

    __table_args__ = (Index("ix_memories_user_persona_kind", "user_id", "persona", "kind"),)


class Conversation(Base, TimestampMixin):
    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    persona: Mapped[str] = mapped_column(String(16), nullable=False, default="unica")
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")

    user: Mapped["User"] = relationship("User", back_populates="conversations")
    messages: Mapped[list["ConversationMessage"]] = relationship(
        "ConversationMessage", back_populates="conversation", cascade="all, delete-orphan"
    )


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # "user" | "assistant" | "system"
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    conversation: Mapped["Conversation"] = relationship("Conversation", back_populates="messages")


class Preference(Base, TimestampMixin):
    __tablename__ = "preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")

    user: Mapped["User"] = relationship("User", back_populates="preferences")

    __table_args__ = (UniqueConstraint("user_id", "key", name="uq_preferences_user_key"),)


class Project(Base, TimestampMixin):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")

    user: Mapped["User"] = relationship("User", back_populates="projects")


class AgentTask(Base, TimestampMixin):
    """A unit of work for one of the seven agents (plan §3, §4).

    ``status``: pending | running | done | failed | reassigned.
    ``agent_name`` is one of ORION, NOVA, PIXEL, ATLAS, NEXUS, QUANTUM,
    CHRONOS (names are specialties, not restrictions — plan §3).

    Phase 7 (task distribution engine): when a row is a subtask of a
    distributed request, ``distributed_task_id`` links it to its parent
    ``DistributedTask`` row, ``step_index`` is its position in the
    parent's plan (0-based), ``depends_on`` is a JSON list of step
    indices that must finish ``done`` before this subtask may run, and
    ``attempts`` counts how many times the engine ran it (1 normally,
    2 when it was reassigned once after a failure, 0 when it was
    skipped because a dependency failed). Standalone agent tasks
    (Phases 3/6) leave ``distributed_task_id`` / ``step_index`` NULL.
    """

    __tablename__ = "agent_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_name: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    payload: Mapped[str] = mapped_column(Text, nullable=False, default="")
    result: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Phase 7 link to the parent distributed task (NULL = standalone
    # task). Added in Phase 7; databases created before it gain the
    # columns via the lightweight migration in init_db().
    distributed_task_id: Mapped[int | None] = mapped_column(
        ForeignKey("distributed_tasks.id", ondelete="SET NULL"), nullable=True, index=True
    )
    step_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    depends_on: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    user: Mapped["User"] = relationship("User", back_populates="agent_tasks")
    distributed_task: Mapped["DistributedTask | None"] = relationship(
        "DistributedTask", back_populates="subtasks"
    )

    __table_args__ = (Index("ix_agent_tasks_user_agent_status", "user_id", "agent_name", "status"),)


class DistributedTask(Base, TimestampMixin):
    """One user request handed to the Phase 7 task distribution engine
    (plan §4).

    ``status``: ``"running"`` while subtasks execute, then ``"done"``
    (every subtask finished), ``"partially_failed"`` (at least one
    subtask finished and at least one failed — the combined answer
    still contains the finished parts, and says plainly which parts
    failed and why), or ``"failed"`` (no subtask finished).
    ``combined_answer`` is the single final answer the engine built
    from the per-subtask results (see ``task_engine/engine.py``).
    ``intent`` is the Core Brain intent the request was classified as.
    The subtasks themselves are ``agent_tasks`` rows linked through
    ``AgentTask.distributed_task_id``.
    """

    __tablename__ = "distributed_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    request: Mapped[str] = mapped_column(Text, nullable=False, default="")
    intent: Mapped[str] = mapped_column(String(32), nullable=False, default="general")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    combined_answer: Mapped[str] = mapped_column(Text, nullable=False, default="")

    user: Mapped["User"] = relationship("User", back_populates="distributed_tasks")
    subtasks: Mapped[list["AgentTask"]] = relationship(
        "AgentTask", back_populates="distributed_task"
    )

    __table_args__ = (Index("ix_distributed_tasks_user", "user_id"),)


class AuditLog(Base):
    """Security audit trail (plan §12). One row per security-relevant event:
    registration, login success/failure, logout, and later phases' events.
    """

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    event: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    user: Mapped["User | None"] = relationship("User", back_populates="audit_logs")


class AgentPermission(Base, TimestampMixin):
    """One per-agent permission grant (Phase 13, plan §12).

    ``permission`` is one of :data:`security.permissions.PERMISSIONS`
    (``browse``, ``send_publish``, ``files``, ``integrations``,
    ``voice``, ``tasks``). ``granted`` False means the owner revoked
    that permission for that agent. A missing row means "granted"
    (the default — every agent can do everything until the owner
    says otherwise, plan §3). One row per (user, agent, permission).
    """

    __tablename__ = "agent_permissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_name: Mapped[str] = mapped_column(String(16), nullable=False)
    permission: Mapped[str] = mapped_column(String(32), nullable=False)
    granted: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    user: Mapped["User"] = relationship("User", back_populates="agent_permissions")

    __table_args__ = (
        UniqueConstraint("user_id", "agent_name", "permission", name="uq_agent_permissions_user_agent_perm"),
        Index("ix_agent_permissions_user_agent", "user_id", "agent_name"),
    )


class WebAuthnCredential(Base):
    """One enrolled WebAuthn (platform authenticator / passkey)
    credential for the owner (Phase 13, plan §12 — optional biometric
    second factor).

    Only the credential id, the public key (raw uncompressed EC point,
    base64url) and the signature counter are stored. No biometric data
    ever reaches this server: the authenticator keeps the biometric
    itself and only proves possession of the private key. A leaked
    database row cannot be used to authenticate — the private key
    never leaves the authenticator.
    """

    __tablename__ = "webauthn_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # base64url credential id, as returned by the authenticator.
    credential_id: Mapped[str] = mapped_column(String(512), unique=True, nullable=False, index=True)
    # base64url of the raw uncompressed P-256 public key point (0x04||x||y).
    public_key: Mapped[str] = mapped_column(Text, nullable=False)
    sign_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    user: Mapped["User"] = relationship("User", back_populates="webauthn_credentials")


# ---------------------------------------------------------------------------
# Master Plan 2 v3, Phase 2 (cloud base) — sync + account deletion.
# ---------------------------------------------------------------------------


class SyncChange(Base):
    """One entry in the full change history (v3 §2 sync, T-24/T-27).

    Every synced write records a row: who, what entity, which
    operation, the new payload (JSON), which device it came from, and
    a per-entity version number (1, 2, 3, …). Conflict rule:

    - Ordinary entities: last change wins — the newest applied row is
      the current state.
    - The loser is NEVER deleted: a superseded row keeps its payload
      in ``loser_payload`` / as its own row, and can be restored
      (``POST /api/v1/sync/restore/{id}``).
    - Sensitive entities (``account``, ``security``,
      ``agent_permissions``, ``account_deletion`` — see
      ``database/sync.py``): NO blind last-write-wins. A conflicting
      write is stored with ``status="conflicted"`` and changes nothing
      until the owner resolves it explicitly.
    """

    __tablename__ = "sync_changes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    operation: Mapped[str] = mapped_column(String(16), nullable=False)  # create | update | delete | restore
    # JSON payload of the new state (for delete: the state before deletion).
    payload: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    # The superseded payload, when this row replaced an older one —
    # kept so the old version is restorable, never silently lost.
    loser_payload: Mapped[str | None] = mapped_column(Text, nullable=True)
    origin_device_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Per-(user, entity_type, entity_id) sequence number.
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # applied | conflicted | resolved | restored
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="applied")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    user: Mapped["User"] = relationship("User", back_populates="sync_changes")

    __table_args__ = (
        Index("ix_sync_changes_user_entity_version", "user_id", "entity_type", "entity_id", "version"),
    )


class SyncQueue(Base):
    """Work queued while offline, applied on reconnect (v3 §2, T-27).

    The client (or a local task) enqueues an operation when the cloud
    is unreachable; on reconnect the queue drains in order. A row is
    never silently dropped: it ends ``applied`` or ``conflicted``
    (with the reason in ``error``), and the payload stays readable.
    """

    __tablename__ = "sync_queue"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    device_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(128), nullable=False)
    operation: Mapped[str] = mapped_column(String(16), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    # pending | applied | conflicted
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship("User", back_populates="sync_queue")


class AccountDeletionRequest(Base):
    """An account-deletion request (v3 §23, user decision 2, T-23).

    Two-step by design: ``requested`` (identity verified by
    re-authentication) → ``confirmed`` (explicit final approval, again
    re-authenticated) → ``completed`` (data deleted). ``cancelled`` is
    the owner changing their mind before completion.

    Retention limits (documented in documentation/cloud-base.md):
    on completion the row itself is KEPT but anonymised
    (``user_id`` → NULL, ``username_hash`` = SHA-256 of the username)
    as the record that a deletion happened, and the security audit
    trail is kept with ``user_id`` NULL (event + time only, no
    personal data). Everything else belonging to the user is deleted.
    """

    __tablename__ = "account_deletion_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # SHA-256 of the username, kept after completion so the request
    # can be proven without keeping the name itself.
    username_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # requested | confirmed | cancelled | completed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="requested")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # What was deleted / retained, as JSON text (written at completion).
    retained_summary: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    user: Mapped["User | None"] = relationship("User", back_populates="deletion_requests")


# ---------------------------------------------------------------------------
# Master Plan 2 v3, Phase 9 (integrations, security, privacy) — per-person
# encrypted API keys (v3 §16/§17, supplement §2).
# ---------------------------------------------------------------------------


class ApiKey(Base, TimestampMixin):
    """One encrypted API key per (owner, provider).

    ``provider`` is one of the eight integration names (``whatsapp``,
    ``facebook``, ``instagram``, ``tiktok``, ``youtube``, ``gmail``,
    ``drive``, ``calendar``) or ``gemini`` (the model provider).
    Nothing else is an accepted provider — a key for an invented
    provider is refused at the service layer, never stored.

    ``encrypted_value`` is the AES-256-GCM ciphertext from
    ``security.memory_encryption.encrypt_memory`` (the same master key
    and the same no-plaintext-fallback rule as long-term memory; see
    ``security/api_keys.py``). The plaintext key is NEVER stored,
    logged, or returned by any API — listings carry only ``key_hint``
    (the last 4 characters, stored at write time so listing never
    needs to decrypt) and the masked display value.
    """

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    # AES-256-GCM ciphertext (versioned ``mem-v1:…`` token).
    encrypted_value: Mapped[str] = mapped_column(Text, nullable=False)
    # Last 4 characters of the key, for masked display (``••••abcd``).
    key_hint: Mapped[str] = mapped_column(String(8), nullable=False, default="")
    # When the key was last replaced (rotation). NULL = never rotated.
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship("User", back_populates="api_keys")

    __table_args__ = (
        UniqueConstraint("user_id", "provider", name="uq_api_keys_user_provider"),
        Index("ix_api_keys_user_provider", "user_id", "provider"),
    )


# ---------------------------------------------------------------------------
# Master Plan 2 v3, Phase 12 (T-29) — persistent background-jobs queue.
# The v3 home for recurring tasks and the offline task queue
# (traceability matrix P1-9b/P1-9c, MISSING until this phase).
# ---------------------------------------------------------------------------


class BackgroundJob(Base, TimestampMixin):
    """One background job, persisted in SQLite/PostgreSQL.

    Statuses: ``queued`` | ``running`` | ``deferred`` | ``done`` |
    ``failed``. A job is NEVER silently dropped: a throttle deferral
    leaves it ``queued`` (status ``deferred`` is only ever a
    transient marker while the runner records the decision — the row
    returns to ``queued`` with a decision-log event), a failure ends
    ``failed`` with the reason in ``last_error`` and the payload
    intact, so it can be re-run. ``next_run_at`` gates the run: a job
    runs only once ``now >= next_run_at``. Recurring jobs carry
    ``interval_seconds``; after a successful run the same row is
    rescheduled (``next_run_at = now + interval``) instead of being
    deleted, so the schedule survives a restart. ``requires_online``
    jobs stay queued while the device is offline and run on
    reconnect — this table IS the offline queue.
    """

    __tablename__ = "background_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # Job kind, e.g. "library_ocr_fill". Must have a registered
    # handler (background_jobs.handlers.HANDLERS); an unregistered
    # kind fails the run with that reason, never silently.
    kind: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # JSON payload for the handler (book id, source URL, ...).
    payload: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    # queued | running | deferred | done | failed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued", index=True)
    # Recurring schedule: NULL = one-shot. Seconds between runs.
    interval_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Earliest time the job may run (NULL = immediately).
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # True = run only while the device is online; offline-created
    # jobs of this kind wait for reconnect.
    requires_online: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Attempts so far (successful + failed runs).
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Runs completed (a recurring job's run count).
    runs_completed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Last failure / deferral reason ("" = none). Never a silent drop.
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # JSON result of the last successful run.
    last_result: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship("User", back_populates="background_jobs")
    events: Mapped[list["BackgroundJobEvent"]] = relationship(
        "BackgroundJobEvent", back_populates="job", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_background_jobs_user_status_next", "user_id", "status", "next_run_at"),
    )


class BackgroundJobEvent(Base):
    """One decision-log entry for a background job.

    Every state change the runner makes is recorded here — enqueue,
    throttle deferral (with the gate's reason), start, completion,
    failure, reschedule — so a deferred job can always show WHY it
    is still queued. The job row is never the only record.
    """

    __tablename__ = "background_job_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("background_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    # enqueued | deferred | started | completed | failed | rescheduled
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    job: Mapped["BackgroundJob"] = relationship("BackgroundJob", back_populates="events")


# ---------------------------------------------------------------------------
# Master Plan 2 v3, Phase 13 — failed-task user notifications
# (re-audit List 2 item 74, traceability matrix P1-9d).
#
# Until Phase 13 a failed subtask left only an ``audit_logs`` row
# (``task_engine.subtask_fail``) — the user was never told. A
# notification is now created on every finally-failed subtask and on
# every distributed task that finishes ``failed`` /
# ``partially_failed`` (see ``task_engine/notifications.py`` and the
# notify calls in ``task_engine/engine.py``). The record is the
# user-facing surface: task id, subtask, reason, timestamp — and it
# stays readable until the user marks it read.
# ---------------------------------------------------------------------------


class TaskNotification(Base, TimestampMixin):
    """One user-facing notice that a task (or subtask) failed.

    ``kind``: ``"subtask_failed"`` (one finally-failed subtask) or
    ``"task_failed"`` (the whole distributed task finished failed /
    partially_failed). ``distributed_task_id`` / ``subtask_id`` link
    back to the ``distributed_tasks`` / ``agent_tasks`` rows (NULL
    when the linked row is gone — the notification itself is kept).
    ``status``: ``"unread"`` | ``"read"``.
    """

    __tablename__ = "task_notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    distributed_task_id: Mapped[int | None] = mapped_column(
        ForeignKey("distributed_tasks.id", ondelete="SET NULL"), nullable=True, index=True
    )
    subtask_id: Mapped[int | None] = mapped_column(
        ForeignKey("agent_tasks.id", ondelete="SET NULL"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False, default="subtask_failed")
    agent_name: Mapped[str | None] = mapped_column(String(16), nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # unread | read
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="unread", index=True)

    user: Mapped["User"] = relationship("User", back_populates="task_notifications")

    __table_args__ = (
        Index("ix_task_notifications_user_status", "user_id", "status"),
    )
