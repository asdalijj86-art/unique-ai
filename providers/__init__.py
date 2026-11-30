"""Model Provider Architecture (Master Plan 2 v3, Phase 9 — supplement §2).

Public surface: :class:`ProviderRegistry` (registry, config, model
selection, usage tracking, failure fallback), :func:`chat_with_fallback`
and :func:`describe_all_providers`. The providers themselves live in
``core_brain/providers`` (mock + Gemini) — this package wraps them,
it does not rebuild them.
"""

from providers.registry import (
    ProviderConfig,
    ProviderRegistry,
    ProviderUsage,
    bind_key_resolver,
    chat_with_fallback,
    describe_all_providers,
)

__all__ = [
    "ProviderConfig",
    "ProviderRegistry",
    "ProviderUsage",
    "bind_key_resolver",
    "chat_with_fallback",
    "describe_all_providers",
]
