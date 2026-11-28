"""Planning — break a request into subtasks with dependencies
(Master Plan 1, Phase 3, plan §4/§8).

Simple requests stay a single subtask (plan §4: no unnecessary seven-way
split). Multi-step requests — explicit "then" chains, numbered steps, or
one step per line — become one subtask per step, each depending on the
previous one. Agent assignment follows the plan §3 specialties (names are
specialties, not restrictions — every agent can do every task; the
assignment only says who leads a step).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

AGENT_FOR_INTENT: dict[str, str] = {
    "greeting": "UNICA",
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


def plan_for(intent: str, message: str) -> Plan:
    """Build a plan for a classified message."""
    agent = AGENT_FOR_INTENT.get(intent, "ORION")
    tool = TOOL_FOR_INTENT.get(intent)
    parts = _split_steps(message)
    if len(parts) <= 1:
        return Plan(
            intent=intent,
            steps=[
                PlanStep(
                    title=message.strip()[:200],
                    agent=agent,
                    tool=tool,
                    tool_args=_tool_args_for(intent, message),
                )
            ],
        )
    steps: list[PlanStep] = []
    for i, part in enumerate(parts):
        steps.append(
            PlanStep(
                title=part[:200],
                agent=agent,
                depends_on=[i - 1] if i > 0 else [],
                # Only the first step carries the tool; later steps build on it.
                tool=tool if i == 0 else None,
                tool_args=_tool_args_for(intent, part) if i == 0 else {},
            )
        )
    return Plan(intent=intent, steps=steps)
