"""Seven-agent roster (Master Plan 1, Phase 6, plan §3).

The seven agents, permanently:

- **ORION** — Research
- **NOVA** — Web Search
- **PIXEL** — Social Media
- **ATLAS** — Files and Documents
- **NEXUS** — Coding and Programming
- **QUANTUM** — Data Analysis
- **CHRONOS** — Scheduling and Tasks

Equal general capabilities (plan §3, binding): a name is a DEFAULT
SPECIALTY, not a restriction. Every agent exposes the SAME capability
set — research, web search, social media, files/documents, coding, data
analysis, scheduling — through the one shared tool registry
(``core_brain/tools.py``) and the Core Brain. The specialty only sets
which agent a capability routes to BY DEFAULT (see
:func:`agent_for_capability` and ``core_brain/planning.py``).

This module is deliberately standalone: it imports nothing from
``core_brain``, ``personalities`` or ``memory``, so the planner and the
personas can import the roster without creating an import cycle. The
single source of truth for agent names lives here; ``personalities``
``AGENT_NAMES`` lists the same seven names in the same order.
"""

from __future__ import annotations

from dataclasses import dataclass

# The seven capability types every agent can perform (plan §3:
# "authorized research, browsing, coding, file management, data
# analysis, social media tasks and scheduling").
CAPABILITIES: tuple[str, ...] = (
    "research",
    "web_search",
    "social_media",
    "files_documents",
    "coding",
    "data_analysis",
    "scheduling",
)

CAPABILITY_LABELS: dict[str, str] = {
    "research": "Research",
    "web_search": "Web Search",
    "social_media": "Social Media",
    "files_documents": "Files and Documents",
    "coding": "Coding and Programming",
    "data_analysis": "Data Analysis",
    "scheduling": "Scheduling and Tasks",
}

# Default routing: capability -> the specialist agent (plan §3).
# A task of any capability may still run under ANY agent; this only
# says who leads it when nobody names an agent.
AGENT_FOR_CAPABILITY: dict[str, str] = {
    "research": "ORION",
    "web_search": "NOVA",
    "social_media": "PIXEL",
    "files_documents": "ATLAS",
    "coding": "NEXUS",
    "data_analysis": "QUANTUM",
    "scheduling": "CHRONOS",
}

# Intent (core_brain/intent.py) -> the specialist agent. Kept here so
# the planner and the roster can never drift apart; planning.py imports
# this mapping.
AGENT_FOR_INTENT: dict[str, str] = {
    "greeting": "UNICA",  # a greeting is answered by a persona, not an agent
    "question": "ORION",
    "research": "ORION",
    "web_search": "NOVA",
    "read_document": "ATLAS",
    "write_code": "NEXUS",
    "run_code": "NEXUS",
    "data_analysis": "QUANTUM",
    "scheduling": "CHRONOS",
    "social_media": "PIXEL",
    "general": "ORION",
}


class UnknownAgentError(ValueError):
    """Raised when a name is not one of the seven agents."""


class UnknownCapabilityError(ValueError):
    """Raised when a capability is not one of the seven capability types."""


@dataclass(frozen=True)
class AgentDefinition:
    """One agent: identity, specialty, and (equal) capabilities.

    ``capabilities`` is ALWAYS the full :data:`CAPABILITIES` tuple —
    the equal-capabilities rule is structural, not a promise in a
    docstring: there is no way to construct an agent with fewer.
    ``specialty_capability`` is the one capability this agent leads by
    default.
    """

    name: str
    specialty: str  # human label, e.g. "Research"
    specialty_capability: str  # one of CAPABILITIES
    description: str
    capabilities: tuple[str, ...] = CAPABILITIES

    def can_execute(self, capability: str) -> bool:
        """True for EVERY capability, for EVERY agent (plan §3).

        Raises :class:`UnknownCapabilityError` for a capability name
        that does not exist at all — "can do everything" does not mean
        "accepts nonsense".
        """
        capability = (capability or "").strip().lower()
        if capability not in CAPABILITIES:
            raise UnknownCapabilityError(
                f"Unknown capability {capability!r}. Capabilities: "
                + ", ".join(CAPABILITIES)
                + "."
            )
        return True

    def as_dict(self, status: str = "idle", open_task_count: int = 0) -> dict:
        return {
            "name": self.name,
            "specialty": self.specialty,
            "specialty_capability": self.specialty_capability,
            "description": self.description,
            "capabilities": list(self.capabilities),
            "status": status,
            "open_task_count": open_task_count,
        }


AGENTS: tuple[AgentDefinition, ...] = (
    AgentDefinition(
        name="ORION",
        specialty="Research",
        specialty_capability="research",
        description=(
            "ORION — Research. Deep research and investigation: finds out "
            "how things work, compares sources, and answers questions "
            "with evidence. Default lead for research and general "
            "questions."
        ),
    ),
    AgentDefinition(
        name="NOVA",
        specialty="Web Search",
        specialty_capability="web_search",
        description=(
            "NOVA — Web Search. Searches the web, looks things up online, "
            "and checks current information. Default lead for web-search "
            "requests."
        ),
    ),
    AgentDefinition(
        name="PIXEL",
        specialty="Social Media",
        specialty_capability="social_media",
        description=(
            "PIXEL — Social Media. Social media work: drafting and "
            "organising posts and shares for Facebook, Instagram, TikTok, "
            "YouTube and WhatsApp (publishing only with the owner's "
            "confirmation — plan §11). Default lead for social-media "
            "requests."
        ),
    ),
    AgentDefinition(
        name="ATLAS",
        specialty="Files and Documents",
        specialty_capability="files_documents",
        description=(
            "ATLAS — Files and Documents. Reads, summarises, explains and "
            "organises plain-text and Markdown files and documents. "
            "Default lead for document work."
        ),
    ),
    AgentDefinition(
        name="NEXUS",
        specialty="Coding and Programming",
        specialty_capability="coding",
        description=(
            "NEXUS — Coding and Programming. Writes, explains and runs "
            "owner-authorized Python code, and builds things on request. "
            "Default lead for coding work."
        ),
    ),
    AgentDefinition(
        name="QUANTUM",
        specialty="Data Analysis",
        specialty_capability="data_analysis",
        description=(
            "QUANTUM — Data Analysis. Analyses data, statistics and "
            "numbers, calculates, and charts what it finds. Default lead "
            "for data-analysis requests."
        ),
    ),
    AgentDefinition(
        name="CHRONOS",
        specialty="Scheduling and Tasks",
        specialty_capability="scheduling",
        description=(
            "CHRONOS — Scheduling and Tasks. Reminders, alarms, calendar "
            "entries, appointments, meetings and to-dos. Default lead for "
            "scheduling requests."
        ),
    ),
)

AGENT_NAMES: tuple[str, ...] = tuple(agent.name for agent in AGENTS)

_BY_NAME: dict[str, AgentDefinition] = {agent.name: agent for agent in AGENTS}


def list_agents() -> list[AgentDefinition]:
    """All seven agents, in plan §3 order."""
    return list(AGENTS)


def normalize_agent_name(name: str | None) -> str:
    """Uppercase + strip an agent name; raises UnknownAgentError."""
    key = (name or "").strip().upper()
    if key not in _BY_NAME:
        raise UnknownAgentError(
            f"Unknown agent {name!r}. Agents: {', '.join(AGENT_NAMES)}."
        )
    return key


def is_valid_agent(name: str | None) -> bool:
    """True when ``name`` is one of the seven agents."""
    return (name or "").strip().upper() in _BY_NAME


def get_agent(name: str | None) -> AgentDefinition:
    """Return one agent's definition; raises UnknownAgentError."""
    return _BY_NAME[normalize_agent_name(name)]


def normalize_capability(capability: str | None) -> str:
    """Lowercase + strip a capability; raises UnknownCapabilityError."""
    key = (capability or "").strip().lower()
    if key not in CAPABILITIES:
        raise UnknownCapabilityError(
            f"Unknown capability {capability!r}. Capabilities: "
            + ", ".join(CAPABILITIES)
            + "."
        )
    return key


def agent_for_capability(capability: str) -> str:
    """The specialist agent for a capability (default routing only)."""
    return AGENT_FOR_CAPABILITY[normalize_capability(capability)]


def agent_for_intent(intent: str) -> str:
    """The specialist agent (or answering persona) for an intent."""
    return AGENT_FOR_INTENT.get((intent or "").strip().lower(), "ORION")
