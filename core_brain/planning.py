"""Planning — break a request into subtasks with dependencies
(Master Plan 1, Phase 3, plan §4/§8).

Simple requests stay a single subtask (plan §4: no unnecessary seven-way
split). Multi-step requests — explicit "then" chains, numbered steps, or
one step per line — become one subtask per step, each depending on the
previous one. Agent assignment follows the plan §3 specialties (names are
specialties, not restrictions — every agent can do every task; the
assignment only says who leads a step). Phase 6: each multi-step part is
classified on its own words, so a mixed request hands each step to its
own specialist, and an explicit ``agent=`` override runs the whole plan
under any single agent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from core_brain.intent import classify_rules


def _agent_for_intent(intent: str) -> str:
    """The specialist for an intent — from the agent roster (the single
    source of truth). Imported lazily so this module never creates an
    import cycle (``agents/__init__`` imports the service, which never
    imports ``core_brain`` at module level)."""
    from agents.roster import AGENT_FOR_INTENT

    return AGENT_FOR_INTENT.get((intent or "").strip().lower(), "ORION")


def _validate_agent_override(agent: str | None) -> str | None:
    """Validate an explicit agent override; raises ValueError if unknown."""
    if agent is None:
        return None
    from agents.roster import normalize_agent_name

    try:
        return normalize_agent_name(agent)
    except ValueError as exc:
        raise ValueError(str(exc)) from exc


# Backwards-compatible alias: the routing map, read from the roster.
# (Phase 3 tests and callers used ``AGENT_FOR_INTENT`` from this module.)
def _roster_agent_for_intent() -> dict[str, str]:
    from agents.roster import AGENT_FOR_INTENT

    return dict(AGENT_FOR_INTENT)


AGENT_FOR_INTENT: dict[str, str] = _roster_agent_for_intent()

TOOL_FOR_INTENT: dict[str, str] = {
    "read_document": "read_document",
    "run_code": "run_code",
}


@dataclass
class PlanStep:
    title: str
    agent: str
    depends_on: list[int] = field(default_factory=list)
    tool: str | None = None
    tool_args: dict = field(default_factory=dict)
    outcome: str = ""  # filled in when the step runs (tool output / note)


@dataclass
class Plan:
    intent: str
    steps: list[PlanStep] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "intent": self.intent,
            "steps": [
                {
                    "index": i,
                    "title": step.title,
                    "agent": step.agent,
                    "depends_on": step.depends_on,
                    "tool": step.tool,
                    "outcome": step.outcome,
                }
                for i, step in enumerate(self.steps)
            ],
        }


_STEP_SPLIT = re.compile(
    r"\s+(?:and\s+)?then\s+|\s*;\s*|\n+",
    re.IGNORECASE,
)
_NUMBERED_STEP = re.compile(r"(?:^|\n)\s*\d+[.)]\s+")
_DOCUMENT_NAME = re.compile(r"([A-Za-z0-9_./-]+\.(?:md|txt))", re.IGNORECASE)
_CODE_AFTER = re.compile(r"```(?:python)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def _split_steps(message: str) -> list[str]:
    """Split a message into explicit steps, if it states more than one."""
    text = message.strip()
    numbered = _NUMBERED_STEP.split(text)
    numbered = [part.strip() for part in numbered if part.strip()]
    if len(numbered) > 1:
        return numbered
    parts = [part.strip() for part in _STEP_SPLIT.split(text) if part.strip()]
    return parts


def _tool_args_for(intent: str, message: str) -> dict:
    if intent == "read_document":
        match = _DOCUMENT_NAME.search(message)
        return {"path": match.group(1)} if match else {}
    if intent == "run_code":
        match = _CODE_AFTER.search(message)
        if match:
            return {"code": match.group(1).strip()}
        return {}
    return {}


def plan_for(intent: str, message: str, agent: str | None = None) -> Plan:
    """Build a plan for a classified message.

    - ``agent`` given → every step runs under THAT agent (the brain can
      run a step under any agent when asked — equal capabilities, plan
      §3). Raises ValueError for an unknown agent name.
    - ``agent`` omitted, single step → the specialist for ``intent``.
    - ``agent`` omitted, multi-step → EACH step is classified on its
      own words and routed to its own specialist (a "research … then
      write python code …" plan leads with ORION and hands the coding
      step to NEXUS), with dependencies chaining step to step.
    """
    override = _validate_agent_override(agent)
    agent_for_step = override or _agent_for_intent(intent)
    tool = TOOL_FOR_INTENT.get(intent)
    parts = _split_steps(message)
    if len(parts) <= 1:
        return Plan(
            intent=intent,
            steps=[
                PlanStep(
                    title=message.strip()[:200],
                    agent=agent_for_step,
                    tool=tool,
                    tool_args=_tool_args_for(intent, message),
                )
            ],
        )
    steps: list[PlanStep] = []
    for i, part in enumerate(parts):
        if override is not None:
            step_agent = override
            step_tool = tool if i == 0 else None
            step_args = _tool_args_for(intent, part) if i == 0 else {}
        else:
            # Route this step by its own words; fall back to the
            # overall intent's agent when the part says nothing
            # classifiable (a bare "compare prices" is general → ORION).
            part_intent = classify_rules(part)
            if part_intent in ("general", "greeting"):
                step_agent = agent_for_step
            else:
                step_agent = _agent_for_intent(part_intent)
            step_tool = TOOL_FOR_INTENT.get(part_intent) if i == 0 else None
            step_args = _tool_args_for(part_intent, part) if i == 0 else {}
        steps.append(
            PlanStep(
                title=part[:200],
                agent=step_agent,
                depends_on=[i - 1] if i > 0 else [],
                # Only the first step carries the tool; later steps build on it.
                tool=step_tool,
                tool_args=step_args,
            )
        )
    return Plan(intent=intent, steps=steps)
