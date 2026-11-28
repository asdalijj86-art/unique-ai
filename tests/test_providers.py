"""Provider interface tests (Master Plan 1, Phase 3).

Covers: mock provider chat + streaming + capability flags, Gemini
provider unconfigured behaviour (no key in this VM — live calls are
UNTESTED), the config-driven factory, and the guarantee that provider
descriptions never leak an API key.
"""

from __future__ import annotations

import os

import pytest

from core_brain.providers import (
    build_provider,
    describe_providers,
    provider_chain,
)
from core_brain.providers.base import ChatMessage, ProviderError
from core_brain.providers.gemini import GeminiProvider
from core_brain.providers.mock import MOCK_LABEL, MockProvider


def test_mock_chat_is_deterministic_and_labelled():
    provider = MockProvider()
    message = [ChatMessage(role="user", content="What is the capital of France?")]
    first = provider.chat(message).text
    second = provider.chat(message).text
    assert first == second
    assert first.startswith(MOCK_LABEL)
    assert "Paris" in first


def test_mock_chat_greeting():
    provider = MockProvider()
    reply = provider.chat([ChatMessage(role="user", content="hello")]).text
    assert reply.startswith(MOCK_LABEL)
    assert "Hello" in reply


def test_mock_streaming_reassembles_to_chat_reply():
    provider = MockProvider()
    messages = [ChatMessage(role="user", content="What is the capital of France?")]
    streamed = "".join(provider.stream(messages)).strip()
    assert streamed == provider.chat(messages).text
    assert len(list(provider.stream(messages))) > 1  # genuinely chunked


def test_mock_capabilities():
    provider = MockProvider()
    assert provider.name == "mock"
    assert provider.model == "mock-1.0"
    assert provider.capabilities.streaming is True
    assert provider.capabilities.vision is False  # no vision: honest "unsupported"
    assert provider.is_configured() is True  # needs no credentials


def test_gemini_not_configured_without_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    provider = GeminiProvider(api_key="")
    assert provider.name == "gemini"
    assert provider.is_configured() is False
    assert provider.capabilities.vision is True
    assert provider.capabilities.streaming is True
    with pytest.raises(ProviderError, match="GEMINI_API_KEY is not set"):
        provider.chat([ChatMessage(role="user", content="hi")])


def test_gemini_model_override_from_env(monkeypatch):
    monkeypatch.setenv("UNIQUE_AI_GEMINI_MODEL", "gemini-2.5-flash")
    assert GeminiProvider(api_key="x").model == "gemini-2.5-flash"


def test_factory_default_is_mock(monkeypatch):
    monkeypatch.delenv("UNIQUE_AI_PROVIDER", raising=False)
    monkeypatch.delenv("UNIQUE_AI_FALLBACK_PROVIDERS", raising=False)
    chain = provider_chain()
    assert [p.name for p in chain] == ["mock"]
    assert isinstance(chain[0], MockProvider)


def test_factory_unknown_provider_rejected():
    with pytest.raises(ValueError, match="Unknown AI provider"):
        build_provider("does-not-exist")


def test_factory_fallback_chain_from_env(monkeypatch):
    monkeypatch.setenv("UNIQUE_AI_PROVIDER", "gemini")
    monkeypatch.setenv("UNIQUE_AI_FALLBACK_PROVIDERS", "mock")
    chain = provider_chain()
    assert [p.name for p in chain] == ["gemini", "mock"]


def test_describe_providers_never_leaks_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "SECRET-KEY-VALUE-12345")
    monkeypatch.setenv("UNIQUE_AI_PROVIDER", "gemini")
    described = describe_providers()
    text = str(described)
    assert "SECRET-KEY-VALUE-12345" not in text
    by_name = {entry["name"]: entry for entry in described}
    assert by_name["gemini"]["active"] is True
    assert by_name["gemini"]["configured"] is True  # key present (bool only)
    assert by_name["mock"]["active"] is False
    assert by_name["mock"]["configured"] is True
