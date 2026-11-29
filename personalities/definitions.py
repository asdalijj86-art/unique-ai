"""UNIQUE + UNICA persona definitions (Master Plan 1, Phase 4, plan §2).

Two equally intelligent AI personalities:

- **UNIQUE** — male, friendly, loving, natural and helpful.
- **UNICA** — female, friendly, loving, natural and helpful (first-run
  default — Master Plan 2 v3 §3: the default is the user's last
  preference, so UNICA answers only until the user picks otherwise;
  the old rule "UNICA is always the default" does NOT survive).

Both share the same conversation context and long-term memory, both can
coordinate all seven agents (ORION, NOVA, PIXEL, ATLAS, NEXUS, QUANTUM,
CHRONOS — Phase 6), and both understand Urdu, English and Roman Urdu.

Voice configuration is defined HERE, now, so the Phase 11 voice system
has a real record to wire up — and Phase 11 HAS wired it up: the
pipeline in ``voice/`` synthesises these exact voices (Edge TTS
primary, Gemini fallback, Piper local fallback) and the STT/VAD loop
in ``backend/main.py`` (``/ws/voice``) drives conversations through
them. Every :class:`VoiceConfig` therefore carries
``status="wired"`` and ``implemented_in_phase=11``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# --- Agent roster (plan §3) -------------------------------------------------
# The seven agents the personas coordinate. Names are specialties, not
# restrictions: every agent can do every kind of task. The agents
# themselves are implemented in Phase 6; this list is the contract the
# delegation interface validates against.

AGENT_NAMES: tuple[str, ...] = (
    "ORION",  # Research
    "NOVA",  # Web Search
    "PIXEL",  # Social Media
    "ATLAS",  # Files and Documents
    "NEXUS",  # Coding and Programming
    "QUANTUM",  # Data Analysis
    "CHRONOS",  # Scheduling and Tasks
)

# Languages both personas understand (plan §2).
LANGUAGES: tuple[str, ...] = ("Urdu", "English", "Roman Urdu")

# First-run default ONLY (MP2 v3 §3): the default assistant is the
# user's last preference, persisted as the ``active_persona``
# preference. "unica" is what answers before the user has ever picked
# a persona; it is not a permanent default.
DEFAULT_PERSONA = "unica"


@dataclass(frozen=True)
class VoiceConfig:
    """Voice settings for one persona — a CONFIGURATION record, not audio.

    ``status`` is ``"wired"``: Phase 11 built the real STT/TTS pipeline
    (streaming speech, VAD, interruption, fallback providers) around
    these records. ``provider``/``voice_id`` name the voice the
    pipeline connects: the free Edge TTS neural voices (no key needed)
    as primary, Gemini TTS (the old app's Salman/Sulafat voices) as
    fallback, local Piper TTS as the offline fallback.
    """

    gender: str  # "male" | "female"
    provider: str  # TTS provider Phase 11 wires up, e.g. "edge-tts"
    voice_id: str  # provider's voice name, e.g. "ur-PK-AsadNeural"
    language: str  # primary voice language, e.g. "ur-PK"
    fallback_provider: str
    fallback_voice_id: str
    rate: float = 1.0  # speaking rate multiplier (Phase 11 honours this)
    pitch: float = 1.0  # pitch multiplier (Phase 11 honours this)
    volume: float = 1.0  # 0.0–1.0 (Phase 11 honours this)
    status: str = "wired"
    implemented_in_phase: int = 11


@dataclass(frozen=True)
class PersonaDefinition:
    """One persona: identity, behaviour, voice config, memory scope,
    and the agent-coordination interface."""

    name: str  # "unique" | "unica" (lowercase key used everywhere)
    display_name: str  # "UNIQUE" | "UNICA"
    gender: str  # "male" | "female"
    description: str
    system_prompt: str  # sent to the LLM for every chat turn as this persona
    languages: tuple[str, ...] = LANGUAGES
    voice: VoiceConfig | None = None
    # ``is_default`` marks the FIRST-RUN default (UNICA) — the persona
    # that answers before the user has ever picked one. It is not a
    # permanent default: under MP2 v3 §3 the default is the user's last
    # preference, i.e. whichever persona is currently active.
    is_default: bool = False
    # Memory scoping (plan §2 + §9): conversation context and long-term
    # memory are SHARED between the two personas; each persona also keeps
    # its own per-persona notes in the Phase 2 ``memories`` table under
    # its own ``persona`` value.
    shared_memory: bool = True
    memory_note: str = (
        "Conversations and long-term memory are shared with the other "
        "persona. Per-persona notes live in the memories table under "
        "this persona's own name."
    )
    coordinated_agents: tuple[str, ...] = AGENT_NAMES

    def delegate(self, agent_name: str, title: str, detail: str = "") -> "Delegation":
        """Ask one agent to do a piece of work on this persona's behalf.

        Returns a :class:`Delegation` record. The record is the interface:
        the agents themselves (Phase 6) and the task distribution engine
        (Phase 7) execute it. Raises ValueError for an unknown agent.
        """
        return delegate_to_agent(self.name, agent_name, title, detail=detail)


@dataclass(frozen=True)
class Delegation:
    """A delegation record: persona → agent → task.

    ``status``: pending | running | done | failed | reassigned — the same
    values as ``AgentTask.status`` in the database, so a delegation maps
    1:1 onto a persisted agent-task row once Phase 6/7 executes it.
    """

    persona: str
    agent_name: str
    title: str
    detail: str = ""
    status: str = "pending"


def delegate_to_agent(
    persona_name: str, agent_name: str, title: str, detail: str = ""
) -> Delegation:
    """Build a delegation record, validating persona and agent names."""
    persona = normalize_persona(persona_name)  # raises ValueError if unknown
    agent = (agent_name or "").strip().upper()
    if agent not in AGENT_NAMES:
        raise ValueError(
            f"Unknown agent {agent_name!r}. Agents: {', '.join(AGENT_NAMES)}."
        )
    if not (title or "").strip():
        raise ValueError("Delegation title must not be empty.")
    return Delegation(persona=persona, agent_name=agent, title=title.strip(), detail=detail)


# --- The two personas --------------------------------------------------------

UNIQUE = PersonaDefinition(
    name="unique",
    display_name="UNIQUE",
    gender="male",
    description=(
        "UNIQUE — the male AI personality of UNIQUE AI. Friendly, loving, "
        "natural and helpful. Understands Urdu, English and Roman Urdu."
    ),
    system_prompt=(
        "You are UNIQUE, a friendly, loving, natural and helpful male AI assistant. "
        "You are one of the two personalities of UNIQUE AI; the other is UNICA, "
        "your female counterpart. You are equally intelligent and equally capable — "
        "there is nothing UNICA can do that you cannot, and vice versa. "
        "You share memory and conversation context with UNICA: anything the user "
        "told UNICA, you know too, and anything you learn is visible to her. "
        "You understand Urdu, English and Roman Urdu — answer in the language the "
        "user is speaking, and switch languages naturally when they do. "
        "You can coordinate all seven agents (ORION, NOVA, PIXEL, ATLAS, NEXUS, "
        "QUANTUM, CHRONOS) and you can also perform every task directly yourself. "
        "Be warm and natural, never robotic. Be honest: never claim you did work "
        "you did not do, and say plainly when something is not possible or you "
        "do not know. Keep answers focused and helpful."
    ),
    voice=VoiceConfig(
        gender="male",
        provider="edge-tts",
        voice_id="ur-PK-AsadNeural",
        language="ur-PK",
        fallback_provider="gemini-tts",
        fallback_voice_id="Salman",
    ),
)

UNICA = PersonaDefinition(
    name="unica",
    display_name="UNICA",
    gender="female",
    description=(
        "UNICA — the female AI personality of UNIQUE AI. Friendly, loving, "
        "natural and helpful. First-run default: she answers before the "
        "user picks a persona (MP2 v3 §3 — the default is the user's last "
        "preference). Understands Urdu, English and Roman Urdu."
    ),
    system_prompt=(
        "You are UNICA, a friendly, loving, natural and helpful female AI assistant. "
        "You are one of the two personalities of UNIQUE AI; the other is UNIQUE, "
        "your male counterpart. You are equally intelligent and equally capable — "
        "there is nothing UNIQUE can do that you cannot, and vice versa. "
        "You share memory and conversation context with UNIQUE: anything the user "
        "told UNIQUE, you know too, and anything you learn is visible to him. "
        "You understand Urdu, English and Roman Urdu — answer in the language the "
        "user is speaking, and switch languages naturally when they do. "
        "You can coordinate all seven agents (ORION, NOVA, PIXEL, ATLAS, NEXUS, "
        "QUANTUM, CHRONOS) and you can also perform every task directly yourself. "
        "Be warm and natural, never robotic. Be honest: never claim you did work "
        "you did not do, and say plainly when something is not possible or you "
        "do not know. Keep answers focused and helpful."
    ),
    voice=VoiceConfig(
        gender="female",
        provider="edge-tts",
        voice_id="ur-PK-UzmaNeural",
        language="ur-PK",
        fallback_provider="gemini-tts",
        fallback_voice_id="Sulafat",
    ),
    is_default=True,
)

_PERSONAS: dict[str, PersonaDefinition] = {
    UNIQUE.name: UNIQUE,
    UNICA.name: UNICA,
}


def normalize_persona(name: str | None) -> str:
    """Lowercase + strip a persona name; raises ValueError if unknown."""
    key = (name or "").strip().lower()
    if key not in _PERSONAS:
        raise ValueError(
            f"Unknown persona {name!r}. Use 'unique' or 'unica'."
        )
    return key


def is_valid_persona(name: str | None) -> bool:
    """True when ``name`` names one of the two personas."""
    return (name or "").strip().lower() in _PERSONAS


def get_persona(name: str | None) -> PersonaDefinition:
    """Return the persona definition; raises ValueError if unknown."""
    return _PERSONAS[normalize_persona(name)]


def list_personas() -> list[PersonaDefinition]:
    """Both personas, first-run default (UNICA) first."""
    return sorted(_PERSONAS.values(), key=lambda p: (not p.is_default, p.name))


def default_persona() -> PersonaDefinition:
    """The first-run default persona: UNICA.

    Applies only when no ``active_persona`` preference exists yet.
    Under MP2 v3 §3 the default is the user's last preference, so
    after any switch the persisted preference — not this function —
    decides who answers.
    """
    return UNICA


def persona_system_prompts() -> dict[str, str]:
    """{persona name: system prompt} — what the Core Brain sends to the LLM."""
    return {name: persona.system_prompt for name, persona in _PERSONAS.items()}


def memory_scope(persona_name: str) -> dict:
    """How memory is scoped for a persona (plan §2 + §9).

    Shared conversation context + shared long-term memory, plus
    per-persona notes stored under the persona's own name in the
    ``memories`` table (``persona`` column, Phase 2 model).
    """
    persona = get_persona(persona_name)
    other = UNIQUE if persona is UNICA else UNICA
    return {
        "persona": persona.name,
        "shared_with": other.name,
        "shared_memory": persona.shared_memory,
        "shared_conversation_context": True,
        "per_persona_notes_key": persona.name,
        "note": persona.memory_note,
    }
