"""Provider-independent model interface (Master Plan 1, Phase 3, plan §8).

Every AI provider implements :class:`BaseProvider`: a chat completion, an
optional streaming completion, a model name, and capability flags (e.g.
vision). The Core Brain talks only to this interface, so the provider is
chosen by configuration (``UNIQUE_AI_PROVIDER``) and never by code changes.

API keys come ONLY from the environment (``GEMINI_API_KEY``) — never
hardcoded, never written to a file by this code.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Iterator


class ProviderError(Exception):
    """A provider call failed (network, auth, quota, bad response, ...)."""


@dataclass
class ProviderCapabilities:
    """What a provider can do. The brain checks these before using a
    feature, and reports honestly when the current provider lacks it."""

    vision: bool = False       # can understand images (image parts in chat)
    streaming: bool = False    # supports token-by-token streaming


@dataclass
class ChatMessage:
    """One turn of a conversation. ``image_bytes``/``image_mime`` carry an
    optional image for vision-capable providers; providers without vision
    must reject such messages with a clear error, not silently ignore them."""

    role: str  # "system" | "user" | "assistant"
    content: str = ""
    image_bytes: bytes | None = None
    image_mime: str | None = None


@dataclass
class ChatResponse:
    text: str
    model: str
    provider: str
    # Optional token counts when the provider reports them.
    usage: dict[str, int] = field(default_factory=dict)


class BaseProvider(ABC):
    """Base class for every AI model provider."""

    #: Stable provider name, e.g. "mock" or "gemini". Used in config and logs.
    name: str = "base"

    @property
    @abstractmethod
    def model(self) -> str:
        """The model identifier this provider talks to."""

    @property
    @abstractmethod
    def capabilities(self) -> ProviderCapabilities:
        """What this provider can do."""

    def is_configured(self) -> bool:
        """True when the provider has everything it needs to answer.

        Providers that need no credentials (e.g. the test mock) return True.
        Providers that need an API key return False until it is set.
        """
        return True

    @abstractmethod
    def chat(self, messages: list[ChatMessage], **kwargs) -> ChatResponse:
        """One chat completion. Raises :class:`ProviderError` on failure."""

    def stream(self, messages: list[ChatMessage], **kwargs) -> Iterator[str]:
        """Yield the reply text in chunks. Default implementation calls
        :meth:`chat` once and yields the whole reply as a single chunk, so
        providers without true streaming still satisfy the interface."""
        yield self.chat(messages, **kwargs).text
