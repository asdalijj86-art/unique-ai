"""UNIQUE AI personalities package (Master Plan 1, Phase 4, plan §2).

UNIQUE (male) and UNICA (female) — equally intelligent, shared memory and
conversation context, switchable without losing anything, both able to
coordinate all seven agents.

Default rule (Master Plan 2 v3 §3): the default is the user's LAST
preference, persisted as ``active_persona``. UNICA is the first-run
default only — she answers until the user picks otherwise.

- :mod:`personalities.definitions` — the two persona definitions, voice
  configs (defined now, wired in Phase 11) and the delegation interface.
- :mod:`personalities.service` — which persona is active for a user,
  persisted in the ``preferences`` table (``active_persona``).
- :mod:`personalities.invocation` — name-invocation routing: a message
  that names the other assistant reaches it (MP2 Phase 4).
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
from personalities.invocation import NameInvocation, detect_name_invocation

__all__ = [
    "AGENT_NAMES",
    "DEFAULT_PERSONA",
    "LANGUAGES",
    "UNICA",
    "UNIQUE",
    "Delegation",
    "NameInvocation",
    "PersonaDefinition",
    "VoiceConfig",
    "default_persona",
    "delegate_to_agent",
    "detect_name_invocation",
    "get_persona",
    "is_valid_persona",
    "list_personas",
    "memory_scope",
    "normalize_persona",
    "persona_system_prompts",
]
