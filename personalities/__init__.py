"""UNIQUE AI personalities package (Master Plan 1, Phase 4, plan §2).

UNIQUE (male) and UNICA (female) — equally intelligent, shared memory and
conversation context, switchable without losing anything, both able to
coordinate all seven agents.

- :mod:`personalities.definitions` — the two persona definitions, voice
  configs (defined now, wired in Phase 11) and the delegation interface.
- :mod:`personalities.service` — which persona is active for a user,
  persisted in the ``preferences`` table (``active_persona``).
"""

from __future__ import annotations

from personalities.definitions import (
    AGENT_NAMES,
    DEFAULT_PERSONA,
    LANGUAGES,
    UNICA,
    UNIQUE,
    Delegation,
    PersonaDefinition,
    VoiceConfig,
    default_persona,
    delegate_to_agent,
    get_persona,
    is_valid_persona,
    list_personas,
    memory_scope,
    normalize_persona,
    persona_system_prompts,
)

__all__ = [
    "AGENT_NAMES",
    "DEFAULT_PERSONA",
    "LANGUAGES",
    "UNICA",
    "UNIQUE",
    "Delegation",
    "PersonaDefinition",
    "VoiceConfig",
    "default_persona",
    "delegate_to_agent",
    "get_persona",
    "is_valid_persona",
    "list_personas",
    "memory_scope",
    "normalize_persona",
    "persona_system_prompts",
]
