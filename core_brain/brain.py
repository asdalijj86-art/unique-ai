"""UNIQUE CORE BRAIN — orchestration (Master Plan 1, Phase 3, plan §8).

One chat turn, in order:

1. **Understand** — route the message to an intent (LLM-backed with a
   real provider, deterministic rules otherwise; see ``intent.py``).
2. **Plan** — break the request into subtasks with dependencies and an
   owning agent per step (see ``planning.py``). Simple requests stay one
   step.
3. **Use tools** — run the steps that name a tool (read a document, run
   owner-authorized code). A tool failure is recorded on the step and the
   turn continues with what succeeded; it never silently pretends the
   tool ran.
4. **Answer** — call the provider with the plan + tool results as context,
   with **retry + backoff** per provider and **fallback to the next
   configured provider** when one keeps failing.

The brain never invents provider output: if every configured provider
fails, it raises :class:`BrainError` and the API returns a 502 — an
honest failure, not a fabricated answer.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from config.settings import Settings, get_settings
from core_brain import intent as intent_module
from core_brain.code_exec import CodeExecError, run_python_code
from core_brain.documents import DocumentError, read_document
from core_brain.planning import Plan, PlanStep, plan_for
from core_brain.providers import provider_chain
from core_brain.providers.base import BaseProvider, ChatMessage, ProviderError
from core_brain.tools import ToolRegistry
from personalities import get_persona, normalize_persona

MAX_ATTEMPTS_PER_PROVIDER = 2
BACKOFF_BASE_SECONDS = 0.5


class BrainError(Exception):
    """The brain could not produce an answer (all providers failed, etc.)."""


@dataclass
class BrainResult:
    answer: str
    intent: str
    provider: str
    persona: str
    plan: Plan
    tools_used: list[str] = field(default_factory=list)
    # Phase 5 (plan §9): the long-term memories recalled for this turn
    # (as plain dicts, from memory/service.py) and how many recent
    # conversation turns were passed in as short-term context.
    recalled_memories: list[dict] = field(default_factory=list)
    recent_turns: int = 0


class CoreBrain:
    """Provider-independent orchestration over a chain of providers."""

    def __init__(
        self,
        providers: list[BaseProvider] | None = None,
        settings: Settings | None = None,
        tools: ToolRegistry | None = None,
        documents_base_dir: str | None = None,
        sleep_fn=time.sleep,
        max_attempts_per_provider: int = MAX_ATTEMPTS_PER_PROVIDER,
    ) -> None:
        self.settings = settings or get_settings()
        self.providers = providers if providers is not None else provider_chain(self.settings)
        if not self.providers:
            raise BrainError("No AI provider is configured.")
        self.sleep_fn = sleep_fn
        self.max_attempts_per_provider = max_attempts_per_provider
        self.documents_base_dir = documents_base_dir
        self.tools = tools or self._default_tools()

    def _default_tools(self) -> ToolRegistry:
        registry = ToolRegistry()
        base_dir = self.documents_base_dir or "."
        registry.register_function(
            "read_document",
            "Read a plain-text (.txt) or Markdown (.md) document under the allowed directory.",
            {"path": "str"},
            lambda path: read_document(path, base_dir),
        )
        registry.register_function(
            "run_code",
            "Run owner-authorized Python code (python3 -c only, timeout, no shell). Owner only.",
            {"code": "str"},
            lambda code: run_python_code(code).stdout,
        )
        return registry

    @property
    def primary_provider(self) -> BaseProvider:
        return self.providers[0]

    # -- one chat turn ----------------------------------------------------

    def chat(
        self,
        message: str,
        persona: str = "unica",
        is_owner: bool = False,
        memory_context: str = "",
        recalled_memories: list[dict] | None = None,
        recent_context: list[dict] | None = None,
        agent: str | None = None,
    ) -> BrainResult:
        """Run one turn: understand → plan → tools → provider answer.

        Phase 5 (plan §9): ``memory_context`` is the recalled long-term
        memory text (built by the caller from
        ``MemoryService.recall_long_term``) and ``recent_context`` the
        last turns of this conversation (``MemoryService.recent_context``)
        — both are included in the provider call, and the recalled
        memories are reported back on the result so the caller (and the
        API response) can say exactly what was recalled. With no memory
        passed in, the turn behaves exactly as before.

        Phase 6 (plan §3): ``agent`` runs the whole turn under that
        agent; omitted, each plan step routes to its own specialist.
        Either way the PERSONA (UNIQUE/UNICA) performs the turn
        directly through this brain — personas never need an agent as
        a middleman, and agents never restrict what the persona can do.
        """
        if not (message or "").strip():
            raise BrainError("Message must not be empty.")
        try:
            persona = normalize_persona(persona)
        except ValueError as exc:
            raise BrainError(str(exc)) from exc
        persona_definition = get_persona(persona)

        detected_intent = intent_module.classify(message, self.primary_provider)
        try:
            # ``agent`` runs the whole turn under THAT agent (Phase 6:
            # the brain can run a step under any agent when asked);
            # omitted, each plan step routes to its own specialist.
            plan = plan_for(detected_intent, message, agent=agent)
        except ValueError as exc:
            raise BrainError(str(exc)) from exc
        tools_used: list[str] = []
        self._run_tool_steps(plan, is_owner=is_owner, tools_used=tools_used)

        system_prompt = persona_definition.system_prompt
        tool_context = "\n".join(
            f"- Step {i} ({step.agent}): {step.outcome}"
            for i, step in enumerate(plan.steps)
            if step.outcome
        )
        if tool_context:
            system_prompt += "\n\nTool results for this request:\n" + tool_context
        plan_summary = "; ".join(
            f"step {i}: {step.title} ({step.agent})" for i, step in enumerate(plan.steps)
        )
        system_prompt += f"\n\nPlan ({detected_intent}): {plan_summary}."
        # Phase 5: recalled long-term memory + recent conversation turns
        # go into the provider call as context (never as invented facts).
        if memory_context:
            system_prompt += (
                "\n\nRecalled long-term memories (use them if relevant; "
                "do not invent facts beyond them):\n" + memory_context
            )
        recent_turns = recent_context or []
        if recent_turns:
            lines = "\n".join(
                f"- {turn.get('role', '')}: {turn.get('content', '')}"
                for turn in recent_turns
            )
            system_prompt += "\n\nRecent conversation (most recent last):\n" + lines

        messages = [
            ChatMessage(role="system", content=system_prompt),
            ChatMessage(role="user", content=message),
        ]
        answer, provider_name = self._complete_with_fallback(messages)
        return BrainResult(
            answer=answer,
            intent=detected_intent,
            provider=provider_name,
            persona=persona,
            plan=plan,
            tools_used=tools_used,
            recalled_memories=list(recalled_memories or []),
            recent_turns=len(recent_turns) // 2 + len(recent_turns) % 2,
        )

    def _run_tool_steps(
        self, plan: Plan, is_owner: bool, tools_used: list[str]
    ) -> None:
        for step in plan.steps:
            if not step.tool:
                continue
            if step.tool == "run_code" and not is_owner:
                step.outcome = "Code execution refused: only the owner may run code."
                continue
            args = dict(step.tool_args)
            if step.tool == "read_document" and not args.get("path"):
                step.outcome = "No document path was given, so no document was read."
                continue
            if step.tool == "run_code" and not args.get("code"):
                step.outcome = "No code was given, so nothing was run."
                continue
            try:
                result = self.tools.call(step.tool, args)
                tools_used.append(step.tool)
                text = str(result)
                step.outcome = text[:2000]
            except (DocumentError, CodeExecError, Exception) as exc:
                # Record the failure on the step; the turn continues.
                step.outcome = f"Tool {step.tool!r} failed: {exc}"

    def _complete_with_fallback(
        self, messages: list[ChatMessage]
    ) -> tuple[str, str]:
        """Try each provider in order, retrying each with backoff.

        Returns (answer, provider_name). Raises BrainError if all fail.
        """
        errors: list[str] = []
        for provider in self.providers:
            if not provider.is_configured():
                errors.append(f"{provider.name}: not configured")
                continue
            for attempt in range(self.max_attempts_per_provider):
                try:
                    response = provider.chat(messages)
                    return response.text, provider.name
                except (ProviderError, Exception) as exc:
                    errors.append(f"{provider.name} attempt {attempt + 1}: {exc}")
                    if attempt + 1 < self.max_attempts_per_provider:
                        self.sleep_fn(BACKOFF_BASE_SECONDS * (2**attempt))
        raise BrainError(
            "All configured providers failed: " + "; ".join(errors)
        )
