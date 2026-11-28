"""Gemini provider — REAL provider via the Generative Language REST API
(Master Plan 1, Phase 3, plan §8).

Implementation choice: plain REST calls with ``httpx`` (already a pinned
dependency) instead of the official ``google-generativeai`` SDK. The calls
used here (``generateContent`` / ``streamGenerateContent``) are small and
stable, so an extra SDK dependency buys nothing and would add a second
client to keep in sync. If the SDK is ever needed (e.g. for file uploads
or tuning), it can be added behind this same interface without touching
the brain.

The API key comes ONLY from the ``GEMINI_API_KEY`` environment variable —
never hardcoded, never written to a file, never logged, and never returned
by any API endpoint. Without it the provider reports "not configured" and
every call raises :class:`ProviderError` with a setup hint.
"""

from __future__ import annotations

import base64
import json
import os
from typing import Iterator

import httpx

from core_brain.providers.base import (
    BaseProvider,
    ChatMessage,
    ChatResponse,
    ProviderCapabilities,
    ProviderError,
)

API_BASE = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODEL = "gemini-2.5-flash"


class GeminiProvider(BaseProvider):
    """Real Gemini provider (REST)."""

    name = "gemini"

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        # Key only from the environment (or an explicit caller-supplied
        # value, e.g. a decrypted stored secret in a later phase) — never
        # from a file this code writes.
        self._api_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")
        self._model = model or os.environ.get("UNIQUE_AI_GEMINI_MODEL", DEFAULT_MODEL)
        self._timeout = timeout

    @property
    def model(self) -> str:
        return self._model

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(vision=True, streaming=True)

    def is_configured(self) -> bool:
        return bool(self._api_key)

    def _require_key(self) -> str:
        if not self._api_key:
            raise ProviderError(
                "GEMINI_API_KEY is not set. Set it in the environment (or .env) "
                "to use the Gemini provider — see documentation/core-brain.md."
            )
        return self._api_key

    def _to_contents(self, messages: list[ChatMessage]) -> tuple[dict | None, list[dict]]:
        """Split messages into Gemini's systemInstruction + contents."""
        system_parts: list[dict] = []
        contents: list[dict] = []
        role_map = {"user": "user", "assistant": "model", "system": "user"}
        for message in messages:
            if message.image_bytes is not None and message.image_mime is None:
                raise ProviderError("Image part is missing its MIME type.")
            parts: list[dict] = []
            if message.content:
                parts.append({"text": message.content})
            if message.image_bytes is not None:
                parts.append(
                    {
                        "inline_data": {
                            "mime_type": message.image_mime,
                            "data": base64.b64encode(message.image_bytes).decode("ascii"),
                        }
                    }
                )
            if message.role == "system":
                system_parts.extend(parts)
            else:
                contents.append({"role": role_map[message.role], "parts": parts})
        system_instruction = {"parts": system_parts} if system_parts else None
        return system_instruction, contents

    def _parse_response(self, payload: dict) -> str:
        try:
            candidates = payload["candidates"]
            parts = candidates[0]["content"]["parts"]
            return "".join(part.get("text", "") for part in parts)
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"Unexpected Gemini response shape: {payload!r:.500}") from exc

    def _headers(self) -> dict[str, str]:
        # Key in a header (not in the URL) so it never lands in logs.
        return {"x-goog-api-key": self._require_key(), "Content-Type": "application/json"}

    def chat(self, messages: list[ChatMessage], **kwargs) -> ChatResponse:
        self._require_key()  # fail fast, before any HTTP client is built
        system_instruction, contents = self._to_contents(messages)
        if not contents:
            raise ProviderError("No user/assistant messages to send to Gemini.")
        body: dict = {"contents": contents}
        if system_instruction:
            body["system_instruction"] = system_instruction
        url = f"{API_BASE}/models/{self._model}:generateContent"
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(url, headers=self._headers(), json=body)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Gemini request failed: {exc}") from exc
        if response.status_code != 200:
            raise ProviderError(
                f"Gemini API error {response.status_code}: {response.text[:500]}"
            )
        return ChatResponse(
            text=self._parse_response(response.json()),
            model=self._model,
            provider=self.name,
        )

    def stream(self, messages: list[ChatMessage], **kwargs) -> Iterator[str]:
        self._require_key()  # fail fast, before any HTTP client is built
        system_instruction, contents = self._to_contents(messages)
        if not contents:
            raise ProviderError("No user/assistant messages to send to Gemini.")
        body: dict = {"contents": contents}
        if system_instruction:
            body["system_instruction"] = system_instruction
        url = f"{API_BASE}/models/{self._model}:streamGenerateContent"
        try:
            with httpx.Client(timeout=self._timeout) as client:
                with client.stream(
                    "POST", url, headers=self._headers(), json=body, params={"alt": "sse"}
                ) as response:
                    if response.status_code != 200:
                        raise ProviderError(
                            f"Gemini API error {response.status_code}: "
                            f"{response.read().decode('utf-8', 'replace')[:500]}"
                        )
                    for line in response.iter_lines():
                        if not line.startswith("data:"):
                            continue
                        payload = json.loads(line[len("data:"):].strip())
                        text = self._parse_response(payload)
                        if text:
                            yield text
        except ProviderError:
            raise
        except httpx.HTTPError as exc:
            raise ProviderError(f"Gemini stream failed: {exc}") from exc
