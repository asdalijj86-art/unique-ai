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
- audit_logs — security audit trail (auth events, etc.)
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
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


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
    memories: Mapped[list["Memory"]] = relationship("Memory", back_populates="user", cascade="all, delete-orphan")
    conversations: Mapped[list["Conversation"]] = relationship("Conversation", back_populates="user", cascade="all, delete-orphan")
    preferences: Mapped[list["Preference"]] = relationship("Preference", back_populates="user", cascade="all, delete-orphan")
    projects: Mapped[list["Project"]] = relationship("Project", back_populates="user", cascade="all, delete-orphan")
    agent_tasks: Mapped[list["AgentTask"]] = relationship("AgentTask", back_populates="user", cascade="all, delete-orphan")
    audit_logs: Mapped[list["AuditLog"]] = relationship("AuditLog", back_populates="user", cascade="all, delete-orphan")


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

    user: Mapped["User"] = relationship("User", back_populates="sessions")


class Memory(Base, TimestampMixin):
    """Short-term or long-term memory, scoped to a persona (plan §9).

    ``persona`` is ``"unique"``, ``"unica"`` or ``"shared"`` (Phase 5:
    shared rows are visible to both personas); ``kind`` is a long-term
    kind (``note`` / ``learning`` / ``preference`` / ``fact``) or the
    legacy Phase 2 ``"short_term"`` / ``"long_term"``. Content is stored
    as text; encrypted-at-rest handling for sensitive memories is a
    Phase 5 concern (backups are Fernet-encrypted — see memory/service.py).
    """

    __tablename__ = "memories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    persona: Mapped[str] = mapped_column(String(16), nullable=False, default="unica")
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="short_term")
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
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
    """

    __tablename__ = "agent_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_name: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    payload: Mapped[str] = mapped_column(Text, nullable=False, default="")
    result: Mapped[str] = mapped_column(Text, nullable=False, default="")

    user: Mapped["User"] = relationship("User", back_populates="agent_tasks")

    __table_args__ = (Index("ix_agent_tasks_user_agent_status", "user_id", "agent_name", "status"),)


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
