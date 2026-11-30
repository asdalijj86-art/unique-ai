"""Model Provider Architecture (Master Plan 2 v3, Phase 9 —
supplement §2).

A thin registry layer over the existing providers in
``core_brain/providers`` (mock + Gemini) — it does NOT rebuild them:

- **Common interface** — every provider already implements
  ``core_brain.providers.base.BaseProvider`` (``chat`` / ``stream`` /
  ``model`` / ``capabilities`` / ``is_configured``). This package
  adds the registry around that interface, never a second one.
- **Provider registry** — ``ProviderRegistry``: look a provider up
  by name, list all of them with their config, model and capability
  flags, and build one with the right key.
- **Provider config + model selection** — ``ProviderConfig``: name,
  model, enabled, and whether the provider may be used as a
  fallback. Selection is explicit: the primary is chosen by name
  (request → ``UNIQUE_AI_PROVIDER`` → settings → ``mock``); nothing
  silently substitutes a different model.
- **Usage tracking** — per-provider counters (calls, successes,
  failures, tokens when the provider reports them) kept in memory
  for this app instance, exposed at ``GET /api/v1/providers/usage``.
  Counters reset on restart; that is stated, not hidden.
- **Failure fallback** — ``chat_with_fallback``: when the primary
  fails, try ONLY providers that are available AND authorised
  (configured + fallback-allowed). The test mock is NEVER an
  implicit fallback — silently answering with fake test replies
  would violate the no-lie rule — unless the operator explicitly
  lists it as an allowed fallback. When no fallback is available,
  the caller gets the honest provider error, never a fabricated
  answer.
- **Keys** — a provider's key comes from the per-person encrypted
  store first (``security/api_keys.py``), environment second. The
  registry never logs or returns a key.
- **No unverified capability claims** — ``describe()`` reports only
  what the provider class declares (``capabilities``) and whether it
  is configured (a key is present, per-person or env). A provider
  that is not configured is reported as such, never as available.
"""

from __future__ import annotations

import contextvars
from contextlib import contextmanager
from dataclasses import dataclass, field

from core_brain.providers import (
    available_provider_names,
    build_provider,
    provider_chain,
)
from core_brain.providers.base import (
    BaseProvider,
    ChatMessage,
    ChatResponse,
    ProviderError,
)
from security.memory_encryption import (
    MemoryEncryptionError,
    MemoryKeyMissingError,
)

# Per-request key resolver (Master Plan 2 v3, Phase 9): a callable
# ``(provider_name) -> str | None`` returning the owner's stored
# per-person key for that provider, bound by the API layer for one
# request. When nothing is bound, the registry falls back to the
# resolver given at construction (if any), then to the environment.
# Same context-local pattern as ``integrations.base`` — it never
# leaks across requests.
_PROVIDER_KEY_RESOLVER: contextvars.ContextVar[object] = contextvars.ContextVar(
    "unique_ai_provider_key_resolver", default=None
)


@contextmanager
def bind_key_resolver(resolver):
    """Bind a per-person key resolver for one request's provider calls."""
    token = _PROVIDER_KEY_RESOLVER.set(resolver)
    try:
        yield
    finally:
        _PROVIDER_KEY_RESOLVER.reset(token)

__all__ = [
    "ProviderConfig",
    "ProviderRegistry",
    "ProviderUsage",
    "chat_with_fallback",
    "describe_all_providers",
]


@dataclass
class ProviderConfig:
    """How one provider is configured in this app."""

    name: str
    model: str
    enabled: bool = True
    # May this provider be used as a fallback when the primary fails?
    # The mock is fallback-allowed ONLY when the operator says so
    # explicitly — in ``UNIQUE_AI_FALLBACK_PROVIDERS`` or by naming it
    # in a single call's ``fallbacks`` — never by default.
    fallback_allowed: bool = True
    # Where the key comes from when one is present: "per-person-store"
    # or "environment" (or "none" when no key is needed / present).
    key_source: str = "none"


@dataclass
class ProviderUsage:
    """In-memory usage counters for one provider (this app instance)."""

    calls: int = 0
    successes: int = 0
    failures: int = 0
    tokens_reported: int = 0

    def as_dict(self) -> dict:
        return {
            "calls": self.calls,
            "successes": self.successes,
            "failures": self.failures,
            "tokens_reported": self.tokens_reported,
        }


class ProviderRegistry:
    """The provider registry (supplement §2).

    ``settings`` is the app Settings (provider + fallback config).
    ``key_resolver`` is an optional callable ``(provider_name) ->
    str | None`` returning a per-person stored key for that provider
    (decrypted server-side only) — when it returns a key, the
    provider is built with it; otherwise the provider reads the
    environment as before. ``fallback_allowlist`` names the providers
    the operator explicitly allows as fallbacks (default: every
    provider EXCEPT ``mock`` — the mock needs an explicit opt-in).
    """

    def __init__(
        self,
        settings=None,
        key_resolver=None,
        fallback_allowlist: list[str] | None = None,
    ) -> None:
        self._settings = settings
        self._key_resolver = key_resolver
        if fallback_allowlist is None:
            import os

            raw = os.environ.get("UNIQUE_AI_FALLBACK_PROVIDERS", "")
            fallback_allowlist = [
                name.strip().lower() for name in raw.split(",") if name.strip()
            ]
        self._fallback_allowlist = [name.lower() for name in fallback_allowlist]
        self._usage: dict[str, ProviderUsage] = {
            name: ProviderUsage() for name in available_provider_names()
        }

    def _resolve_key(self, name: str) -> str | None:
        """The owner's stored per-person key for ``name``, if any —
        request-bound resolver first, then the construction-time one.
        A resolver failure means "no stored key" — EXCEPT a
        key/decryption failure (``MemoryKeyMissingError`` /
        ``MemoryEncryptionError``, e.g. a wrong or rotated
        ``UNIQUE_AI_MEMORY_KEY``), which propagates loudly: it must
        never silently look like "no stored key" and fall back to
        the environment key."""
        bound = _PROVIDER_KEY_RESOLVER.get()
        for resolver in (bound, self._key_resolver):
            if resolver is None:
                continue
            try:
                value = resolver(name)
            except (MemoryKeyMissingError, MemoryEncryptionError):
                raise
            except Exception:
                continue
            if value:
                return value
        return None

    # -- lookup ----------------------------------------------------------

    def names(self) -> list[str]:
        return available_provider_names()

    def build(self, name: str) -> BaseProvider:
        """Build one provider, with a per-person key when stored."""
        clean = (name or "").strip().lower()
        if clean not in available_provider_names():
            raise ValueError(
                f"Unknown AI provider {name!r}. Available: "
                + ", ".join(available_provider_names())
                + "."
            )
        key = self._resolve_key(clean)
        if clean == "gemini" and key:
            from core_brain.providers.gemini import GeminiProvider

            return GeminiProvider(api_key=key)
        return build_provider(clean, self._settings)

    def config_for(self, name: str) -> ProviderConfig:
        """The config + live state of one provider."""
        provider = self.build(name)
        key_source = "none"
        if provider.name == "mock":
            # The test mock needs no key at all.
            key_source = "none"
        elif self._resolve_key(provider.name):
            key_source = "per-person-store"
        elif provider.is_configured():
            key_source = "environment"
        return ProviderConfig(
            name=provider.name,
            model=provider.model,
            enabled=True,
            fallback_allowed=(
                provider.name != "mock" or provider.name in self._fallback_allowlist
            ),
            key_source=key_source,
        )

    def describe(self) -> list[dict]:
        """Every provider: name, model, capabilities, configured-ness
        and key source. Never includes a key value."""
        chain = provider_chain(self._settings)
        active = chain[0].name if chain else "mock"
        out = []
        for name in self.names():
            provider = self.build(name)
            config = self.config_for(name)
            out.append(
                {
                    "name": provider.name,
                    "model": provider.model,
                    "active": provider.name == active,
                    "configured": provider.is_configured(),
                    "key_source": config.key_source,
                    "vision": provider.capabilities.vision,
                    "streaming": provider.capabilities.streaming,
                    "fallback_allowed": config.fallback_allowed,
                    "usage": self._usage[provider.name].as_dict(),
                }
            )
        return out

    def usage(self) -> dict[str, dict]:
        """Usage counters for every provider (this app instance)."""
        return {name: u.as_dict() for name, u in self._usage.items()}

    # -- chat with fallback ----------------------------------------------

    def chat_with_fallback(
        self,
        messages: list[ChatMessage],
        primary: str | None = None,
        fallbacks: list[str] | None = None,
    ) -> ChatResponse:
        """Chat via ``primary``, falling back on failure — only to
        providers that are available AND authorised.

        Fallback candidates are ``fallbacks`` (or the configured
        chain) minus the primary, filtered to providers that are
        configured AND fallback-allowed. The mock is excluded unless
        the operator explicitly allowed it. When every candidate
        fails — or there is none — the LAST provider error is raised
        honestly (``ProviderError``), never a fabricated answer.
        Every attempt is counted in the usage tracker.
        """
        chain = provider_chain(self._settings, primary=primary, fallbacks=fallbacks)
        if not chain:
            raise ProviderError("No AI provider is configured.")
        primary_name = chain[0].name
        # A fallback named explicitly in THIS call is authorised for
        # this call — that is an explicit operator decision, same as
        # listing it in UNIQUE_AI_FALLBACK_PROVIDERS. The mock is
        # still never an IMPLICIT fallback: it must be named either
        # here or in the environment allowlist.
        explicit_fallbacks = {
            name.strip().lower() for name in (fallbacks or []) if name.strip()
        }
        # Candidate NAMES in chain order. "Configured" is judged on
        # the provider BUILT WITH the per-person key when one is
        # stored — a Gemini key that lives only in the per-person
        # store still counts as configured (the env-only chain build
        # would wrongly report it as unconfigured).
        candidates: list[str] = []
        seen: set[str] = set()
        for provider in chain:
            if provider.name in seen:
                continue
            seen.add(provider.name)
            if provider.name == primary_name:
                candidates.append(provider.name)
                continue
            if not self.build(provider.name).is_configured():
                continue
            config = self.config_for(provider.name)
            if not config.fallback_allowed and provider.name not in explicit_fallbacks:
                continue
            candidates.append(provider.name)
        if not candidates:
            raise ProviderError(
                f"Provider {primary_name!r} is not available and no "
                "authorised fallback is configured."
            )
        last_error: ProviderError | None = None
        for name in candidates:
            usage = self._usage.setdefault(name, ProviderUsage())
            usage.calls += 1
            try:
                # Rebuild with the per-person key when one is stored,
                # so the key actually used is the owner's own.
                live = self.build(name)
                response = live.chat(messages)
            except ProviderError as exc:
                usage.failures += 1
                last_error = exc
                continue
            usage.successes += 1
            if response.usage:
                usage.tokens_reported += sum(
                    int(v) for v in response.usage.values() if isinstance(v, int)
                )
            return response
        assert last_error is not None
        raise last_error


def describe_all_providers(settings=None, key_resolver=None) -> list[dict]:
    """Describe every provider without holding a registry instance."""
    return ProviderRegistry(settings=settings, key_resolver=key_resolver).describe()


def chat_with_fallback(
    messages: list[ChatMessage],
    settings=None,
    primary: str | None = None,
    fallbacks: list[str] | None = None,
    key_resolver=None,
) -> ChatResponse:
    """Module-level convenience: one chat with fallback, no registry
    instance needed (a throwaway registry is built)."""
    registry = ProviderRegistry(settings=settings, key_resolver=key_resolver)
    return registry.chat_with_fallback(messages, primary=primary, fallbacks=fallbacks)
