"""Mock provider — TEST-ONLY, never real AI (Master Plan 1, Phase 3).

Deterministic, offline, needs no credentials. Its replies are labelled
``[MOCK — test-only, not real AI]`` so a mock answer can never be mistaken
for a real model answer. Used by the test suite and as the default provider
when no real provider is configured, so the backend stays runnable without
an API key.

Never configure the mock as a production fallback: a silent fallback to
fake answers would violate the project's no-lie rule.
"""

from __future__ import annotations

from typing import Iterator

from core_brain.providers.base import (
    BaseProvider,
    ChatMessage,
    ChatResponse,
    ProviderCapabilities,
)

MOCK_LABEL = "[MOCK — test-only, not real AI]"


class MockProvider(BaseProvider):
    """Deterministic test-only provider."""

    name = "mock"

    def __init__(self, model: str = "mock-1.0") -> None:
        self._model = model

    @property
    def model(self) -> str:
        return self._model

    @property
    def capabilities(self) -> ProviderCapabilities:
        # No vision: image understanding must honestly report "unsupported".
        return ProviderCapabilities(vision=False, streaming=True)

    def _reply(self, messages: list[ChatMessage]) -> str:
        user_text = ""
        for message in reversed(messages):
            if message.role == "user" and message.content:
                user_text = message.content
                break
        lowered = user_text.lower()
        # A couple of deterministic facts so tests can assert on content.
        if "capital of france" in lowered:
            reply = f"{MOCK_LABEL} The capital of France is Paris. (You asked: {user_text!r})"
        elif lowered.strip() in ("hello", "hi", "salam", "assalam o alaikum", "assalamu alaikum"):
            reply = f"{MOCK_LABEL} Hello! I am the test-only mock provider. (You asked: {user_text!r})"
        else:
            reply = f"{MOCK_LABEL} You said: {user_text!r}"
        # Phase 5: prove recalled memory reached the provider call — when
        # the brain passes recalled long-term memory in the system prompt,
        # the mock echoes it back (truncated), so a test can assert the
        # recall actually happened. A real provider would use the same
        # system-prompt context to answer from it.
        for message in messages:
            if message.role == "system" and "Recalled long-term memories" in (message.content or ""):
                block = message.content.split("Recalled long-term memories", 1)[1].strip()
                reply += f"\n(Recalled context used: {block[:500]})"
                break
        return reply

    def chat(self, messages: list[ChatMessage], **kwargs) -> ChatResponse:
        return ChatResponse(text=self._reply(messages), model=self.model, provider=self.name)

    def stream(self, messages: list[ChatMessage], **kwargs) -> Iterator[str]:
        # Yield word-by-word so streaming behaviour is genuinely exercised.
        for word in self._reply(messages).split(" "):
            yield word + " "
