"""UNIQUE AI memory package (Master Plan 1, Phase 5, plan §9).

Shared memory over the Phase 2 SQLite tables: short-term memory (recent
conversation turns), long-term memory (notes / learnings / preferences /
facts, per-persona and shared), conversation history, user preferences,
project memory, agent task history, LIKE-based ranked search, editing
and deletion (audited), and JSON export / Fernet-encrypted backup with
deterministic merge-or-replace import.

See ``memory/service.py`` and ``documentation/memory.md``. The old app's
vault / JSON memory stores are never touched by this package.
"""

from __future__ import annotations

from memory.service import (
    ALL_KINDS,
    EXPORT_FORMAT,
    EXPORT_VERSION,
    LONG_TERM_KINDS,
    MemoryDecryptionError,
    MemoryError,
    MemoryNotFound,
    MemoryService,
    MemoryValidationError,
    export_memory,
    import_memory,
    make_backup,
)

__all__ = [
    "ALL_KINDS",
    "EXPORT_FORMAT",
    "EXPORT_VERSION",
    "LONG_TERM_KINDS",
    "MemoryDecryptionError",
    "MemoryError",
    "MemoryNotFound",
    "MemoryService",
    "MemoryValidationError",
    "export_memory",
    "import_memory",
    "make_backup",
]
