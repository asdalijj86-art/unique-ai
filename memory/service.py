"""Shared memory service for UNIQUE AI (Master Plan 1, Phase 5, plan §9).

One service over the Phase 2 SQLite tables — no new database, no
migration of the old app's vault/JSON stores (those are never touched;
see ``documentation/memory.md``).

What lives where
---------------
- **Short-term memory** — the recent turns of a conversation. These are
  the ``conversation_messages`` rows the brain already persists on every
  chat turn; :meth:`MemoryService.recent_context` reads the last N turns
  back. No duplicate short-term rows are written.
- **Long-term memory** — ``memories`` rows with ``kind`` in
  ``note`` / ``learning`` / ``preference`` / ``fact`` (``"long_term"``
  is also accepted as a legacy kind from Phase 2 tests). A row's
  ``persona`` is ``"unique"``, ``"unica"`` or ``"shared"``: a shared row
  is visible to both personas; a per-persona row is visible only to
  that persona. (The Phase 2 ``kind`` values ``"short_term"`` /
  ``"long_term"`` are kept valid at the service layer so existing rows
  keep working; the API only creates the four long-term kinds.)
- **Conversation history** — ``conversations`` + ``conversation_messages``.
- **User preferences** — the ``preferences`` table (key/value, one row
  per user+key; ``active_persona`` lives here too, Phase 4).
- **Project memory** — ``memories`` rows linked to a project through
  ``Memory.project_id`` (``kind="note"``).
- **Agent task history** — the ``agent_tasks`` table (Phase 3 writes one
  row per brain plan step).

Search
------
LIKE-based ranking over memories + conversation messages (see
:func:`_score`). FTS5 was considered and deliberately NOT used: an FTS5
virtual table needs a shadow table kept in sync with the real tables,
and it is SQLite-only — the plan requires the same code to work against
PostgreSQL later by changing only ``DATABASE_URL``. LIKE works
unchanged on both. Ranking is deterministic: title hits beat content
hits, more token hits beat fewer, newer beats older on ties.

Export / backup / import
------------------------
:func:`export_memory` produces a versioned JSON document (``format`` =
``"unique-ai-memory-export"``, ``version`` 1). :func:`make_backup`
wraps the same document in an envelope; when ``UNIQUE_AI_SECRET_KEY``
is configured the document is Fernet-encrypted (Phase 2
``security/secrets.py``) and the envelope says ``"encrypted": true`` —
when no key is configured the backup is plaintext JSON and the envelope
says ``"encrypted": false`` **honestly** (never claim encryption that
did not happen). :func:`import_memory` accepts either shape and either
merges (skips exact duplicates, upserts preferences) or replaces
(wipes the user's memory tables first, preserving only the
``active_persona`` preference) — deterministically, and it reports
``imported`` / ``skipped`` counts per section.

Encryption at rest (security audit fix, Defect 1)
-------------------------------------------------
Long-term memory content is stored AES-256-GCM-encrypted in the
``memories`` table (``database/models.py`` ``EncryptedMemoryText``):
the database holds ciphertext only; the application layer always sees
plaintext, so search, recall, export and chat work exactly as before.
The key comes only from ``UNIQUE_AI_MEMORY_KEY``; a missing key fails
loudly instead of storing plaintext. API secrets stay Fernet-encrypted
(``security/secrets.py``) — the two mechanisms are deliberately
separate. Legacy plaintext rows stay readable until
``memory/migration.py`` encrypts them.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy.orm import Session as SASession

from database.models import (
    AgentTask,
    Conversation,
    ConversationMessage,
    Memory,
    Preference,
    Project,
)
from security.audit import write_audit_log
from security.secrets import SecretKeyMissingError, decrypt_secret, encrypt_secret

LONG_TERM_KINDS = frozenset({"note", "learning", "preference", "fact"})
# Legacy Phase 2 kinds, still valid at the service layer (existing rows
# and Phase 2 tests use them); the API only creates LONG_TERM_KINDS.
ALL_KINDS = LONG_TERM_KINDS | {"short_term", "long_term"}
PERSONAS = frozenset({"unique", "unica", "shared"})
EXPORT_FORMAT = "unique-ai-memory-export"
BACKUP_FORMAT = "unique-ai-memory-backup"
EXPORT_VERSION = 1

AUDIT_MEMORY_CREATE = "memory.create"
AUDIT_MEMORY_UPDATE = "memory.update"
AUDIT_MEMORY_DELETE = "memory.delete"
AUDIT_MEMORY_IMPORT = "memory.import"
AUDIT_MEMORY_EXPORT = "memory.export"

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)

# Words that carry no meaning for recall/search (question words, articles,
# pronouns, politeness). They are dropped from both the query and the
# indexed text so "What is the capital of France?" never recalls a memory
# just because it also contains "the".
STOPWORDS = frozenset(
    {
        "the", "a", "an", "and", "or", "of", "to", "in", "on", "for",
        "with", "is", "are", "was", "were", "be", "been", "being",
        "what", "when", "where", "who", "whom", "why", "how",
        "tell", "me", "please", "about", "do", "does", "did",
        "you", "your", "yours", "i", "it", "its", "this", "that",
        "these", "those", "as", "at", "by", "from", "more", "can",
        "could", "would", "should", "will", "shall", "my", "we",
        "he", "she", "they", "them", "his", "her", "their", "am",
        "if", "then", "than", "so", "such", "into", "over",
    }
)


class MemoryError(ValueError):
    """A memory operation failed (message is safe to show)."""


class MemoryNotFound(MemoryError):
    """The requested memory / conversation / project does not exist."""


class MemoryDecryptionError(MemoryError):
    """An encrypted backup cannot be decrypted (no key / wrong key)."""


class MemoryValidationError(MemoryError):
    """The caller's input is invalid (bad kind, persona, empty content…)."""


def _commit(db: SASession) -> None:
    """Commit, translating a wrapped memory key/encryption error back
    to the clean error (SQLAlchemy wraps bind-param failures in
    StatementError — see ``unwrap_memory_error``). The session is
    rolled back first so the caller can keep using it."""
    from security.memory_encryption import unwrap_memory_error

    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        cause = unwrap_memory_error(exc)
        if cause is not None:
            raise cause from exc
        raise


def _tokens(text: str) -> list[str]:
    """Lower-cased word tokens (Unicode-aware, so Urdu words work too),
    minus stopwords."""
    return [
        t.lower()
        for t in _TOKEN_RE.findall(text or "")
        if len(t) >= 2 and t.lower() not in STOPWORDS
    ]


def _token_hit(query_token: str, tokens: set[str]) -> bool:
    """Exact match, or (for tokens of 3+ letters) a prefix/plural-style
    substring match — so a search for "mango" finds "mangoes"."""
    if query_token in tokens:
        return True
    if len(query_token) >= 3:
        return any(
            query_token in token or token in query_token
            for token in tokens
            if len(token) >= 3
        )
    return False


def _score(query_tokens: list[str], title: str, content: str) -> int:
    """Deterministic relevance score: title hit = 3, content hit = 1."""
    if not query_tokens:
        return 0
    title_tokens = set(_tokens(title))
    content_tokens = set(_tokens(content))
    score = 0
    for token in set(query_tokens):
        if _token_hit(token, title_tokens):
            score += 3
        elif _token_hit(token, content_tokens):
            score += 1
    return score


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _validate_persona(persona: str) -> str:
    value = (persona or "").strip().lower()
    if value not in PERSONAS:
        raise MemoryValidationError("persona must be 'unique', 'unica' or 'shared'.")
    return value


def _validate_kind(kind: str, *, long_term_only: bool = False) -> str:
    value = (kind or "").strip().lower()
    allowed = LONG_TERM_KINDS if long_term_only else ALL_KINDS
    if value not in allowed:
        raise MemoryValidationError(
            "kind must be one of: " + ", ".join(sorted(allowed)) + "."
        )
    return value


def _validate_content(content: str) -> str:
    text = (content or "").strip()
    if not text:
        raise MemoryValidationError("content must not be empty.")
    if len(text) > 20000:
        raise MemoryValidationError("content must be at most 20000 characters.")
    return text


def _memory_dict(row: Memory) -> dict:
    return {
        "id": row.id,
        "persona": row.persona,
        "kind": row.kind,
        "title": row.title,
        "content": row.content,
        "project_id": row.project_id,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


class MemoryService:
    """All shared-memory operations for one user."""

    def __init__(self, db: SASession, user_id: int) -> None:
        self.db = db
        self.user_id = user_id

    # -- long-term memory -------------------------------------------------

    def create_memory(
        self,
        content: str,
        kind: str = "note",
        persona: str = "shared",
        title: str = "",
        project_id: int | None = None,
    ) -> Memory:
        """Store one long-term memory. Returns the created row."""
        kind = _validate_kind(kind, long_term_only=True)
        persona = _validate_persona(persona)
        content = _validate_content(content)
        title = (title or "").strip()[:256]
        if project_id is not None:
            project = (
                self.db.query(Project)
                .filter(Project.id == project_id, Project.user_id == self.user_id)
                .first()
            )
            if project is None:
                raise MemoryNotFound(f"Project {project_id} not found.")
        row = Memory(
            user_id=self.user_id,
            persona=persona,
            kind=kind,
            title=title,
            content=content,
            project_id=project_id,
        )
        self.db.add(row)
        _commit(self.db)
        self.db.refresh(row)
        write_audit_log(
            self.db,
            AUDIT_MEMORY_CREATE,
            user_id=self.user_id,
            detail=f"Memory {row.id} created (kind={kind}, persona={persona}).",
        )
        return row

    def get_memory(self, memory_id: int) -> Memory:
        row = (
            self.db.query(Memory)
            .filter(Memory.id == memory_id, Memory.user_id == self.user_id)
            .first()
        )
        if row is None:
            raise MemoryNotFound(f"Memory {memory_id} not found.")
        return row

    def list_memories(
        self,
        persona: str | None = None,
        kind: str | None = None,
        limit: int = 100,
    ) -> list[Memory]:
        """All long-term memories, newest first. ``persona`` filters to
        rows stored under that persona OR shared rows (a persona always
        sees shared memory)."""
        query = self.db.query(Memory).filter(Memory.user_id == self.user_id)
        if persona is not None:
            persona = _validate_persona(persona)
            if persona != "shared":
                query = query.filter(Memory.persona.in_([persona, "shared"]))
            else:
                query = query.filter(Memory.persona == "shared")
        if kind is not None:
            query = query.filter(Memory.kind == _validate_kind(kind))
        return (
            query.order_by(Memory.created_at.desc(), Memory.id.desc())
            .limit(max(1, min(limit, 500)))
            .all()
        )

    def update_memory(
        self,
        memory_id: int,
        title: str | None = None,
        content: str | None = None,
        kind: str | None = None,
        persona: str | None = None,
    ) -> Memory:
        """Edit a memory. Only the fields given are changed."""
        row = self.get_memory(memory_id)
        if title is not None:
            row.title = title.strip()[:256]
        if content is not None:
            row.content = _validate_content(content)
        if kind is not None:
            row.kind = _validate_kind(kind, long_term_only=True)
        if persona is not None:
            row.persona = _validate_persona(persona)
        _commit(self.db)
        self.db.refresh(row)
        write_audit_log(
            self.db,
            AUDIT_MEMORY_UPDATE,
            user_id=self.user_id,
            detail=f"Memory {memory_id} updated.",
        )
        return row

    def delete_memory(self, memory_id: int) -> None:
        row = self.get_memory(memory_id)
        self.db.delete(row)
        self.db.commit()
        write_audit_log(
            self.db,
            AUDIT_MEMORY_DELETE,
            user_id=self.user_id,
            detail=f"Memory {memory_id} deleted (kind={row.kind}, persona={row.persona}).",
        )

    # -- recall (what the brain calls) ------------------------------------

    def recall_long_term(
        self, query: str, persona: str = "unica", limit: int = 5
    ) -> list[Memory]:
        """Long-term memories relevant to ``query`` for ``persona``.

        Shared rows + rows stored under that persona, ranked by token
        overlap (title beats content), newest first on ties. With no
        usable query tokens, the most recent memories are returned.
        """
        persona = _validate_persona(persona)
        if persona == "shared":
            visible = ["shared"]
        else:
            visible = [persona, "shared"]
        rows = (
            self.db.query(Memory)
            .filter(
                Memory.user_id == self.user_id,
                Memory.persona.in_(visible),
                Memory.kind.in_(list(LONG_TERM_KINDS) + ["long_term"]),
            )
            .order_by(Memory.created_at.desc(), Memory.id.desc())
            .all()
        )
        tokens = _tokens(query)
        if not tokens:
            return rows[: max(1, min(limit, 20))]
        scored = [
            (_score(tokens, row.title, row.content), row) for row in rows
        ]
        scored = [(s, r) for (s, r) in scored if s > 0]
        # Rows are already newest-first; a stable sort by score keeps the
        # newest first among equal scores.
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [row for _, row in scored[: max(1, min(limit, 20))]]

    # -- short-term memory / conversation history -------------------------

    def recent_context(
        self, conversation_id: int, turns: int = 6
    ) -> list[ConversationMessage]:
        """The last ``turns`` turns (user + assistant messages) of a
        conversation, oldest first. This IS the short-term memory: the
        brain persists every turn as messages, and recall reads them
        back here. Raises MemoryNotFound for a conversation that is not
        the user's."""
        conversation = (
            self.db.query(Conversation)
            .filter(
                Conversation.id == conversation_id,
                Conversation.user_id == self.user_id,
            )
            .first()
        )
        if conversation is None:
            raise MemoryNotFound(f"Conversation {conversation_id} not found.")
        messages = (
            self.db.query(ConversationMessage)
            .filter(ConversationMessage.conversation_id == conversation_id)
            .order_by(ConversationMessage.id.desc())
            .limit(max(1, turns) * 2)
            .all()
        )
        return list(reversed(messages))

    def list_conversations(self, limit: int = 50) -> list[dict]:
        """Conversation history, newest first, with message counts."""
        rows = (
            self.db.query(Conversation)
            .filter(Conversation.user_id == self.user_id)
            .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
            .limit(max(1, min(limit, 200)))
            .all()
        )
        out: list[dict] = []
        for conv in rows:
            messages = (
                self.db.query(ConversationMessage)
                .filter(ConversationMessage.conversation_id == conv.id)
                .order_by(ConversationMessage.id.desc())
                .limit(1)
                .all()
            )
            count = (
                self.db.query(ConversationMessage)
                .filter(ConversationMessage.conversation_id == conv.id)
                .count()
            )
            out.append(
                {
                    "id": conv.id,
                    "persona": conv.persona,
                    "title": conv.title,
                    "message_count": count,
                    "last_message": messages[0].content if messages else None,
                    "created_at": _iso(conv.created_at),
                    "updated_at": _iso(conv.updated_at),
                }
            )
        return out

    def get_conversation(self, conversation_id: int) -> dict:
        """One conversation with its full message history."""
        conversation = (
            self.db.query(Conversation)
            .filter(
                Conversation.id == conversation_id,
                Conversation.user_id == self.user_id,
            )
            .first()
        )
        if conversation is None:
            raise MemoryNotFound(f"Conversation {conversation_id} not found.")
        messages = (
            self.db.query(ConversationMessage)
            .filter(ConversationMessage.conversation_id == conversation_id)
            .order_by(ConversationMessage.id)
            .all()
        )
        return {
            "id": conversation.id,
            "persona": conversation.persona,
            "title": conversation.title,
            "created_at": _iso(conversation.created_at),
            "updated_at": _iso(conversation.updated_at),
            "messages": [
                {
                    "id": m.id,
                    "role": m.role,
                    "content": m.content,
                    "created_at": _iso(m.created_at),
                }
                for m in messages
            ],
        }

    def delete_conversation(self, conversation_id: int) -> None:
        """Delete one conversation and all of its messages. Audited —
        a conversation deletion is a destructive action (Phase 13)."""
        conversation = (
            self.db.query(Conversation)
            .filter(
                Conversation.id == conversation_id,
                Conversation.user_id == self.user_id,
            )
            .first()
        )
        if conversation is None:
            raise MemoryNotFound(f"Conversation {conversation_id} not found.")
        self.db.query(ConversationMessage).filter(
            ConversationMessage.conversation_id == conversation_id
        ).delete(synchronize_session=False)
        self.db.delete(conversation)
        self.db.commit()
        write_audit_log(
            self.db,
            "memory.conversation_delete",
            user_id=self.user_id,
            detail=f"Conversation {conversation_id} deleted ({conversation.title!r}).",
        )

    # -- searchable memory -------------------------------------------------

    def search(
        self, query: str, persona: str | None = None, limit: int = 20
    ) -> dict:
        """Full-text search (LIKE-based ranking, see module docstring)
        over long-term memories AND conversation messages.

        Returns ``{"memories": [...], "messages": [...]}``, each entry
        carrying its ``score``. Memories are scoped to ``persona``
        (shared rows always visible); messages come from all of the
        user's conversations.
        """
        tokens = _tokens(query)
        if not tokens:
            raise MemoryValidationError("Search query must not be empty.")
        limit = max(1, min(limit, 100))
        if persona is not None:
            persona = _validate_persona(persona)
            visible = ["shared"] if persona == "shared" else [persona, "shared"]
        else:
            visible = ["unique", "unica", "shared"]
        memories = (
            self.db.query(Memory)
            .filter(
                Memory.user_id == self.user_id,
                Memory.persona.in_(visible),
            )
            .all()
        )
        found_memories = []
        for row in memories:
            score = _score(tokens, row.title, row.content)
            if score > 0:
                entry = _memory_dict(row)
                entry["score"] = score
                found_memories.append(entry)
        found_memories.sort(
            key=lambda e: (e["score"], e["created_at"] or "", e["id"]), reverse=True
        )

        conversations = (
            self.db.query(Conversation)
            .filter(Conversation.user_id == self.user_id)
            .all()
        )
        conv_persona = {c.id: c.persona for c in conversations}
        conv_ids = [c.id for c in conversations]
        found_messages: list[dict] = []
        if conv_ids:
            rows = (
                self.db.query(ConversationMessage)
                .filter(ConversationMessage.conversation_id.in_(conv_ids))
                .all()
            )
            for row in rows:
                score = _score(tokens, "", row.content)
                if score > 0:
                    found_messages.append(
                        {
                            "id": row.id,
                            "conversation_id": row.conversation_id,
                            "conversation_persona": conv_persona.get(row.conversation_id),
                            "role": row.role,
                            "content": row.content,
                            "score": score,
                            "created_at": _iso(row.created_at),
                        }
                    )
        found_messages.sort(
            key=lambda e: (e["score"], e["created_at"] or "", e["id"]), reverse=True
        )
        return {
            "memories": found_memories[:limit],
            "messages": found_messages[:limit],
        }

    # -- preferences -------------------------------------------------------

    def get_preference(self, key: str) -> str | None:
        row = (
            self.db.query(Preference)
            .filter(Preference.user_id == self.user_id, Preference.key == key)
            .first()
        )
        return row.value if row else None

    def set_preference(self, key: str, value: str) -> Preference:
        key = (key or "").strip()
        if not key or len(key) > 128:
            raise MemoryValidationError("Preference key must be 1–128 characters.")
        row = (
            self.db.query(Preference)
            .filter(Preference.user_id == self.user_id, Preference.key == key)
            .first()
        )
        if row is None:
            row = Preference(user_id=self.user_id, key=key, value=value or "")
            self.db.add(row)
        else:
            row.value = value or ""
        self.db.commit()
        self.db.refresh(row)
        return row

    def list_preferences(self) -> list[Preference]:
        return (
            self.db.query(Preference)
            .filter(Preference.user_id == self.user_id)
            .order_by(Preference.key)
            .all()
        )

    # -- project memory ----------------------------------------------------

    def add_project_note(
        self,
        project_id: int,
        content: str,
        title: str = "",
        persona: str = "shared",
    ) -> Memory:
        """Attach a note to a project (a long-term memory linked by
        ``project_id``). Raises MemoryNotFound for an unknown project."""
        project = (
            self.db.query(Project)
            .filter(Project.id == project_id, Project.user_id == self.user_id)
            .first()
        )
        if project is None:
            raise MemoryNotFound(f"Project {project_id} not found.")
        return self.create_memory(
            content=content,
            kind="note",
            persona=persona,
            title=title,
            project_id=project_id,
        )

    def list_project_notes(self, project_id: int) -> list[Memory]:
        project = (
            self.db.query(Project)
            .filter(Project.id == project_id, Project.user_id == self.user_id)
            .first()
        )
        if project is None:
            raise MemoryNotFound(f"Project {project_id} not found.")
        return (
            self.db.query(Memory)
            .filter(
                Memory.user_id == self.user_id,
                Memory.project_id == project_id,
            )
            .order_by(Memory.created_at.desc(), Memory.id.desc())
            .all()
        )

    # -- agent task history -------------------------------------------------

    def agent_task_history(
        self,
        agent_name: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[AgentTask]:
        """Past agent tasks, newest first, optionally filtered by agent
        (ORION/NOVA/PIXEL/ATLAS/NEXUS/QUANTUM/CHRONOS) and/or status
        (pending/running/done/failed/reassigned)."""
        query = self.db.query(AgentTask).filter(AgentTask.user_id == self.user_id)
        if agent_name is not None:
            query = query.filter(AgentTask.agent_name == agent_name.strip().upper())
        if status is not None:
            query = query.filter(AgentTask.status == status.strip().lower())
        return (
            query.order_by(AgentTask.created_at.desc(), AgentTask.id.desc())
            .limit(max(1, min(limit, 200)))
            .all()
        )


# -- export / backup / import (module functions, used by service + API) ----


def export_memory(db: SASession, user_id: int) -> dict:
    """Export ALL of a user's memory as one versioned JSON document."""
    memories = (
        db.query(Memory)
        .filter(Memory.user_id == user_id)
        .order_by(Memory.id)
        .all()
    )
    conversations = (
        db.query(Conversation)
        .filter(Conversation.user_id == user_id)
        .order_by(Conversation.id)
        .all()
    )
    conv_ids = [c.id for c in conversations]
    messages: list[ConversationMessage] = []
    if conv_ids:
        messages = (
            db.query(ConversationMessage)
            .filter(ConversationMessage.conversation_id.in_(conv_ids))
            .order_by(ConversationMessage.id)
            .all()
        )
    preferences = (
        db.query(Preference).filter(Preference.user_id == user_id).all()
    )
    projects = (
        db.query(Project).filter(Project.user_id == user_id).order_by(Project.id).all()
    )
    tasks = (
        db.query(AgentTask)
        .filter(AgentTask.user_id == user_id)
        .order_by(AgentTask.id)
        .all()
    )
    return {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "exported_at": _utcnow_iso(),
        "memories": [_memory_dict(m) for m in memories],
        "conversations": [
            {
                "id": c.id,
                "persona": c.persona,
                "title": c.title,
                "created_at": _iso(c.created_at),
                "updated_at": _iso(c.updated_at),
            }
            for c in conversations
        ],
        "messages": [
            {
                "id": m.id,
                "conversation_id": m.conversation_id,
                "role": m.role,
                "content": m.content,
                "created_at": _iso(m.created_at),
            }
            for m in messages
        ],
        "preferences": [
            {"key": p.key, "value": p.value} for p in preferences
        ],
        "projects": [
            {
                "id": p.id,
                "name": p.name,
                "description": p.description,
                "created_at": _iso(p.created_at),
                "updated_at": _iso(p.updated_at),
            }
            for p in projects
        ],
        "agent_tasks": [
            {
                "id": t.id,
                "agent_name": t.agent_name,
                "title": t.title,
                "status": t.status,
                "payload": t.payload,
                "result": t.result,
                "created_at": _iso(t.created_at),
                "updated_at": _iso(t.updated_at),
            }
            for t in tasks
        ],
    }


def make_backup(db: SASession, user_id: int) -> dict:
    """Build a backup envelope around :func:`export_memory`.

    Encrypted with Fernet when ``UNIQUE_AI_SECRET_KEY`` is set
    (``"encrypted": true``); otherwise plaintext JSON with
    ``"encrypted": false`` — stated honestly, never claimed otherwise.
    """
    import json

    document = export_memory(db, user_id)
    try:
        token = encrypt_secret(json.dumps(document, ensure_ascii=False))
    except SecretKeyMissingError:
        return {
            "format": BACKUP_FORMAT,
            "version": EXPORT_VERSION,
            "encrypted": False,
            "exported_at": document["exported_at"],
            "data": document,
        }
    return {
        "format": BACKUP_FORMAT,
        "version": EXPORT_VERSION,
        "encrypted": True,
        "exported_at": document["exported_at"],
        "data": token,
    }


def _unwrap_backup(payload: dict) -> dict:
    """Accept a plaintext export or an encrypted backup envelope and
    return the export document. Raises MemoryValidationError on a bad
    shape and MemoryError when an encrypted backup cannot be decrypted
    (e.g. no key configured)."""
    import json

    if not isinstance(payload, dict):
        raise MemoryValidationError("Import payload must be a JSON object.")
    fmt = payload.get("format")
    if fmt == BACKUP_FORMAT:
        if payload.get("version") != EXPORT_VERSION:
            raise MemoryValidationError(
                f"Unsupported backup version: {payload.get('version')!r}."
            )
        if payload.get("encrypted"):
            try:
                text = decrypt_secret(str(payload.get("data", "")))
            except SecretKeyMissingError as exc:
                raise MemoryDecryptionError(
                    "This backup is encrypted but no UNIQUE_AI_SECRET_KEY is "
                    "configured, so it cannot be decrypted."
                ) from exc
            except ValueError as exc:
                raise MemoryDecryptionError(
                    "Could not decrypt this backup: invalid token or wrong key."
                ) from exc
            try:
                document = json.loads(text)
            except ValueError as exc:
                raise MemoryValidationError("Decrypted backup is not valid JSON.") from exc
            if not isinstance(document, dict):
                raise MemoryValidationError("Decrypted backup is not a JSON object.")
            return document
        document = payload.get("data")
        if not isinstance(document, dict):
            raise MemoryValidationError("Plaintext backup has no export document.")
        return document
    if fmt == EXPORT_FORMAT:
        return payload
    raise MemoryValidationError(
        "Unknown import format: expected 'unique-ai-memory-export' or "
        "'unique-ai-memory-backup'."
    )


def import_memory(
    db: SASession, user_id: int, payload: dict, mode: str = "merge"
) -> dict:
    """Restore memory from an export document or backup envelope.

    ``mode="merge"`` (default): import rows that are not already present
    (exact duplicates skipped; preferences upserted by key; projects
    matched by name; conversations matched by title+persona, messages
    re-linked to the matched/new conversation). ``mode="replace"``:
    delete the user's existing memories, conversations (+messages),
    preferences, projects and agent tasks first — except the
    ``active_persona`` preference, which is preserved so a restore never
    silently switches persona — then import everything.

    Returns per-section ``{"imported": n, "skipped": n}`` counts plus
    ``skipped_reasons`` (capped at 20 entries).
    """
    if mode not in ("merge", "replace"):
        raise MemoryValidationError("mode must be 'merge' or 'replace'.")
    document = _unwrap_backup(payload)
    if document.get("format") != EXPORT_FORMAT or document.get("version") != EXPORT_VERSION:
        raise MemoryValidationError(
            "Unknown import format: expected 'unique-ai-memory-export' version 1."
        )
    for section in ("memories", "conversations", "messages", "preferences", "projects", "agent_tasks"):
        if section in document and not isinstance(document[section], list):
            raise MemoryValidationError(f"Section {section!r} must be a list.")

    counts = {s: {"imported": 0, "skipped": 0} for s in
              ("memories", "conversations", "messages", "preferences", "projects", "agent_tasks")}
    skipped_reasons: list[str] = []

    def _skip(section: str, reason: str) -> None:
        counts[section]["skipped"] += 1
        if len(skipped_reasons) < 20:
            skipped_reasons.append(f"{section}: {reason}")

    if mode == "replace":
        active = (
            db.query(Preference)
            .filter(Preference.user_id == user_id, Preference.key == "active_persona")
            .first()
        )
        active_value = active.value if active else None
        db.query(Memory).filter(Memory.user_id == user_id).delete()
        db.query(ConversationMessage).filter(
            ConversationMessage.conversation_id.in_(
                db.query(Conversation.id).filter(Conversation.user_id == user_id)
            )
        ).delete(synchronize_session=False)
        db.query(Conversation).filter(Conversation.user_id == user_id).delete()
        db.query(Preference).filter(Preference.user_id == user_id).delete()
        db.query(Project).filter(Project.user_id == user_id).delete()
        db.query(AgentTask).filter(AgentTask.user_id == user_id).delete()
        db.flush()
        if active_value is not None:
            db.add(Preference(user_id=user_id, key="active_persona", value=active_value))
            db.flush()

    # Projects first (memories may link to them by old id).
    project_id_map: dict[int, int] = {}
    for item in document.get("projects", []):
        if not isinstance(item, dict) or not (item.get("name") or "").strip():
            _skip("projects", "missing name")
            continue
        existing = (
            db.query(Project)
            .filter(Project.user_id == user_id, Project.name == item["name"].strip())
            .first()
        )
        if existing is not None:
            project_id_map[item.get("id")] = existing.id
            _skip("projects", f"project {item['name']!r} already exists")
            continue
        row = Project(
            user_id=user_id,
            name=item["name"].strip()[:256],
            description=(item.get("description") or "")[:20000],
        )
        db.add(row)
        db.flush()
        project_id_map[item.get("id")] = row.id
        counts["projects"]["imported"] += 1

    # Memories.
    for item in document.get("memories", []):
        if not isinstance(item, dict):
            _skip("memories", "not an object")
            continue
        try:
            kind = _validate_kind(item.get("kind", "note"), long_term_only=True)
            persona = _validate_persona(item.get("persona", "shared"))
            content = _validate_content(item.get("content", ""))
        except MemoryValidationError as exc:
            _skip("memories", str(exc))
            continue
        title = (item.get("title") or "").strip()[:256]
        old_project_id = item.get("project_id")
        new_project_id = project_id_map.get(old_project_id) if old_project_id else None
        # Dedup CANNOT compare ciphertext in SQL: every encryption uses
        # a fresh random nonce, so the same plaintext encrypts to a
        # different token each time (and an equality filter would never
        # match). Compare decrypted content in Python instead — the ORM
        # decrypts Memory.content on load (AES-GCM, audit fix Defect 1).
        duplicate = None
        for candidate in (
            db.query(Memory)
            .filter(
                Memory.user_id == user_id,
                Memory.persona == persona,
                Memory.kind == kind,
                Memory.title == title,
                Memory.project_id == new_project_id,
            )
            .all()
        ):
            if candidate.content == content:
                duplicate = candidate
                break
        if duplicate is not None:
            _skip("memories", f"duplicate of memory {duplicate.id}")
            continue
        db.add(
            Memory(
                user_id=user_id,
                persona=persona,
                kind=kind,
                title=title,
                content=content,
                project_id=new_project_id,
            )
        )
        counts["memories"]["imported"] += 1

    # Conversations (matched by title+persona so messages can re-link).
    conversation_id_map: dict[int, int] = {}
    for item in document.get("conversations", []):
        if not isinstance(item, dict):
            _skip("conversations", "not an object")
            continue
        persona = (item.get("persona") or "unica").strip().lower()
        if persona not in ("unique", "unica"):
            _skip("conversations", f"bad persona {persona!r}")
            continue
        title = (item.get("title") or "").strip()[:256]
        existing = (
            db.query(Conversation)
            .filter(
                Conversation.user_id == user_id,
                Conversation.persona == persona,
                Conversation.title == title,
            )
            .first()
        )
        if existing is not None:
            conversation_id_map[item.get("id")] = existing.id
            _skip("conversations", f"conversation {title!r} already exists")
            continue
        row = Conversation(user_id=user_id, persona=persona, title=title)
        db.add(row)
        db.flush()
        conversation_id_map[item.get("id")] = row.id
        counts["conversations"]["imported"] += 1

    # Messages (need a mapped conversation; skip orphans).
    for item in document.get("messages", []):
        if not isinstance(item, dict):
            _skip("messages", "not an object")
            continue
        role = (item.get("role") or "").strip()
        content = (item.get("content") or "")
        if role not in ("user", "assistant", "system") or not content.strip():
            _skip("messages", "bad role or empty content")
            continue
        new_conv_id = conversation_id_map.get(item.get("conversation_id"))
        if new_conv_id is None:
            _skip("messages", "conversation not imported")
            continue
        duplicate = (
            db.query(ConversationMessage)
            .filter(
                ConversationMessage.conversation_id == new_conv_id,
                ConversationMessage.role == role,
                ConversationMessage.content == content,
            )
            .first()
        )
        if duplicate is not None:
            _skip("messages", "duplicate message")
            continue
        db.add(
            ConversationMessage(
                conversation_id=new_conv_id, role=role, content=content
            )
        )
        counts["messages"]["imported"] += 1

    # Preferences (upsert by key).
    for item in document.get("preferences", []):
        if not isinstance(item, dict) or not (item.get("key") or "").strip():
            _skip("preferences", "missing key")
            continue
        key = item["key"].strip()[:128]
        row = (
            db.query(Preference)
            .filter(Preference.user_id == user_id, Preference.key == key)
            .first()
        )
        if row is None:
            db.add(Preference(user_id=user_id, key=key, value=item.get("value") or ""))
        else:
            row.value = item.get("value") or ""
        counts["preferences"]["imported"] += 1

    # Agent tasks.
    for item in document.get("agent_tasks", []):
        if not isinstance(item, dict) or not (item.get("title") or "").strip():
            _skip("agent_tasks", "missing title")
            continue
        agent = (item.get("agent_name") or "").strip().upper()
        status = (item.get("status") or "pending").strip().lower()
        if agent not in ("ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS"):
            _skip("agent_tasks", f"bad agent {agent!r}")
            continue
        if status not in ("pending", "running", "done", "failed", "reassigned"):
            _skip("agent_tasks", f"bad status {status!r}")
            continue
        duplicate = (
            db.query(AgentTask)
            .filter(
                AgentTask.user_id == user_id,
                AgentTask.agent_name == agent,
                AgentTask.title == item["title"].strip()[:256],
                AgentTask.status == status,
                AgentTask.payload == (item.get("payload") or ""),
                AgentTask.result == (item.get("result") or ""),
            )
            .first()
        )
        if duplicate is not None:
            _skip("agent_tasks", "duplicate task")
            continue
        db.add(
            AgentTask(
                user_id=user_id,
                agent_name=agent,
                title=item["title"].strip()[:256],
                status=status,
                payload=(item.get("payload") or ""),
                result=(item.get("result") or ""),
            )
        )
        counts["agent_tasks"]["imported"] += 1

    _commit(db)
    write_audit_log(
        db,
        AUDIT_MEMORY_IMPORT,
        user_id=user_id,
        detail=f"Memory import ({mode}): "
        + ", ".join(f"{s}={c['imported']}" for s, c in counts.items())
        + ".",
    )
    return {"mode": mode, "counts": counts, "skipped_reasons": skipped_reasons}
