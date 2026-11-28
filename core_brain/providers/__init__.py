"""Provider factory — config-driven selection (Master Plan 1, Phase 3).

Selection order: explicit argument → ``UNIQUE_AI_PROVIDER`` env var →
``Settings.provider`` → ``"mock"`` (default: runnable with no key).

Fallback chain: ``UNIQUE_AI_FALLBACK_PROVIDERS`` (comma-separated, e.g.
``"gemini,mock"``). Empty by default — the brain only falls back to
providers the operator explicitly configured. In particular the mock is
NEVER an implicit fallback: silently answering with fake test replies
would violate the project's no-lie rule.
"""

from __future__ import annotations

import os

from config.settings import Settings, get_settings
from core_brain.providers.base import BaseProvider
from core_brain.providers.gemini import GeminiProvider
from core_brain.providers.mock import MockProvider

_PROVIDERS: dict[str, type[BaseProvider]] = {
    "mock": MockProvider,
    "gemini": GeminiProvider,
}

DEFAULT_PROVIDER = "mock"


def available_provider_names() -> list[str]:
    return sorted(_PROVIDERS)


def build_provider(name: str, settings: Settings | None = None) -> BaseProvider:
    """Build one provider by name. Raises ValueError for unknown names."""
    provider_cls = _PROVIDERS.get(name.strip().lower())
    if provider_cls is None:
        raise ValueError(
            f"Unknown AI provider {name!r}. Available: {', '.join(available_provider_names())}."
        )
    return provider_cls()


def provider_chain(
    settings: Settings | None = None,
    primary: str | None = None,
    fallbacks: list[str] | None = None,
) -> list[BaseProvider]:
    """Ordered provider chain: primary first, then each configured fallback.

    Names are de-duplicated (a name appearing twice is built once).
    """
    settings = settings or get_settings()
    primary_name = (
        primary
        or os.environ.get("UNIQUE_AI_PROVIDER")
        or getattr(settings, "provider", None)
        or DEFAULT_PROVIDER
    )
    if fallbacks is None:
        raw = os.environ.get("UNIQUE_AI_FALLBACK_PROVIDERS") or getattr(
            settings, "fallback_providers", ""
        )
        fallbacks = [name.strip() for name in str(raw).split(",") if name.strip()]
    names = [primary_name, *[name for name in fallbacks if name != primary_name]]
    return [build_provider(name, settings) for name in names]


def describe_providers(settings: Settings | None = None) -> list[dict]:
    """Public provider info for GET /api/brain/providers.

    NEVER includes any API key — only whether a provider is configured
    (key present) and which one is active.
    """
    chain = provider_chain(settings)
    active = chain[0].name if chain else DEFAULT_PROVIDER
    described = []
    for name in available_provider_names():
        provider = build_provider(name, settings)
        described.append(
            {
                "name": provider.name,
                "model": provider.model,
                "active": provider.name == active,
                "configured": provider.is_configured(),
                "vision": provider.capabilities.vision,
                "streaming": provider.capabilities.streaming,
            }
        )
    return described
