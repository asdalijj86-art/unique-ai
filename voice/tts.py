"""TTS service + fallback chain (Master Plan 1, Phase 11, plan §10).

Primary: Edge TTS (free, no key) — :class:`voice.edge_tts_client.EdgeTTSClient`.
Fallback: Gemini TTS (the voices the old app used — UNIQUE ``Salman``,
UNICA ``Sulafat``) — :class:`GeminiTTSClient`.
Local fallback: Piper TTS (offline, no key) —
:class:`voice.piper_tts.PiperTTSClient`.

The fallback chain is HONEST about its state:

- No ``GEMINI_API_KEY`` in the environment → the Gemini fallback is
  **unconfigured**, and a primary failure falls through to Piper
  instead of pretending Gemini spoke. (The old message "fallback
  unavailable: no API key" is still what the chain reports when
  Gemini is skipped — see :meth:`TTSService.synthesize`.)
- A key IS present → Gemini is attempted for real through the
  Gemini ``generateContent`` audio API. Live Gemini TTS calls are
  UNTESTED in this VM (no key exists here — never invent one); the
  code path is real, documented, and covered only by its
  unconfigured-behaviour test.
- Piper speaks only when Edge fails AND Gemini is unconfigured or
  fails. On a normal network Edge answers first and Piper never
  runs; in this VM Edge's WebSocket handshake is refused (HTTP 403),
  so Piper is the voice that actually speaks here — the closest
  working equivalent, documented in ``documentation/voice.md``.

Providers stream different formats — Edge/Gemini return MP3, Piper
returns WAV — so :meth:`TTSService.synthesize` yields
``(provider, media_type, mp3_or_wav_chunk)`` and callers forward the
media type with the audio.
"""

from __future__ import annotations

import base64
import os
import ssl
from collections.abc import AsyncGenerator

import httpx

from voice.edge_tts_client import EdgeTTSClient
from voice.errors import TTSError, VoiceProviderUnavailable
from voice.piper_tts import PiperTTSClient
from voice.proxy import default_ssl_context, resolve_proxy
from voice.settings import VoiceSettings

# Media type per provider (Edge/Gemini stream MP3, Piper returns WAV).
MEDIA_TYPES = {"edge-tts": "audio/mpeg", "gemini-tts": "audio/mpeg", "piper-tts": "audio/wav"}

# Gemini TTS: REST generateContent with an audio response modality.
# Model default is the current Gemini TTS model; override with
# UNIQUE_AI_GEMINI_TTS_MODEL. The voice name is the persona's fallback
# voice id (Salman / Sulafat).
GEMINI_TTS_MODEL = os.environ.get(
    "UNIQUE_AI_GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts"
)
GEMINI_TTS_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    f"{GEMINI_TTS_MODEL}:generateContent"
)


class GeminiTTSClient:
    """Gemini text-to-speech (fallback provider).

    Real REST client; unconfigured without ``GEMINI_API_KEY``.
    Live calls are UNTESTED in this VM (no key) — see module docstring.
    """

    def __init__(self, api_key: str | None = None):
        self._api_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    async def stream_audio(
        self,
        text: str,
        voice_id: str,
        rate: float = 1.0,
        volume: float = 1.0,
        pitch: float = 1.0,
    ) -> AsyncGenerator[bytes, None]:
        """Yield MP3 bytes for ``text`` in Gemini voice ``voice_id``.

        Gemini TTS returns one base64 audio payload per call (not a
        chunked stream), so this yields a single chunk; the interface
        stays an async generator so the fallback chain treats both
        providers identically. Rate/volume/pitch are not adjustable
        per-call in the Gemini TTS API — they are accepted and ignored
        (documented in ``documentation/voice.md``), the Edge primary
        honours them.
        """
        if not self.configured:
            raise VoiceProviderUnavailable("fallback unavailable: no API key")
        if not (text or "").strip():
            raise TTSError("Cannot synthesise empty text.")
        # Gemini TTS prompt: the text itself is the prompt; the voice
        # is selected in speechConfig.
        payload = {
            "contents": [{"parts": [{"text": f"Say in a natural voice: {text}"}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_id}}
                },
            },
        }
        proxy = resolve_proxy()
        context: ssl.SSLContext = default_ssl_context()
        try:
            async with httpx.AsyncClient(
                proxy=proxy, trust_env=False, verify=context, timeout=120.0
            ) as client:
                response = await client.post(
                    GEMINI_TTS_URL,
                    headers={"x-goog-api-key": self._api_key},
                    json=payload,
                )
        except Exception as exc:
            raise TTSError(
                f"Gemini TTS failed: {type(exc).__name__}: {exc}"
            ) from exc
        if response.status_code != 200:
            raise TTSError(
                f"Gemini TTS failed: HTTP {response.status_code}: "
                f"{response.text[:200]}"
            )
        try:
            data = response.json()["candidates"][0]["content"]["parts"][0][
                "inlineData"
            ]["data"]
        except (KeyError, IndexError, TypeError) as exc:
            raise TTSError("Gemini TTS returned no audio data.") from exc
        audio = base64.b64decode(data)
        if not audio:
            raise TTSError("Gemini TTS returned empty audio.")
        yield audio


class TTSService:
    """Synthesise speech for a persona, primary first, fallbacks next.

    ``synthesize`` yields ``(provider, media_type, audio_chunk)``
    triples so the caller knows which provider actually spoke and
    what format the bytes are — the API reports both in the response
    (``X-Voice-Provider`` header + ``Content-Type``).
    """

    def __init__(
        self,
        edge_client: EdgeTTSClient | None = None,
        gemini_client: GeminiTTSClient | None = None,
        piper_client: PiperTTSClient | None = None,
    ):
        self.edge = edge_client or EdgeTTSClient()
        self.gemini = gemini_client or GeminiTTSClient()
        self.piper = piper_client or PiperTTSClient()

    @staticmethod
    def media_type_for(provider: str) -> str:
        return MEDIA_TYPES.get(provider, "audio/mpeg")

    def describe_providers(self) -> list[dict]:
        """Provider status for ``GET /api/voice/status`` — no secrets."""
        return [
            {
                "name": "edge-tts",
                "role": "primary",
                "configured": True,
                "needs_key": False,
                "media_type": "audio/mpeg",
                "note": "Free Microsoft Edge neural voices, no API key.",
            },
            {
                "name": "gemini-tts",
                "role": "fallback",
                "configured": self.gemini.configured,
                "needs_key": True,
                "media_type": "audio/mpeg",
                "note": (
                    "Configured (GEMINI_API_KEY is set)."
                    if self.gemini.configured
                    else "fallback unavailable: no API key"
                ),
            },
            self.piper.describe(),
        ]

    async def synthesize(
        self, settings: VoiceSettings, text: str
    ) -> AsyncGenerator[tuple[str, str, bytes], None]:
        """Yield ``(provider, media_type, audio_chunk)`` for ``text``.

        Tries Edge TTS first, then the Gemini fallback when a key is
        configured, then local Piper TTS. When every provider fails,
        the error names every provider and every reason — nothing is
        ever faked, and no beep or placeholder audio is substituted.
        """
        failures: list[str] = []
        try:
            async for chunk in self.edge.stream_audio(
                text,
                settings.voice_id,
                rate=settings.rate,
                volume=settings.volume,
                pitch=settings.pitch,
            ):
                yield "edge-tts", "audio/mpeg", chunk
            return
        except Exception as exc:  # primary failed — try the fallbacks
            failures.append(f"edge-tts ({type(exc).__name__}: {exc})")
        if self.gemini.configured:
            try:
                async for chunk in self.gemini.stream_audio(
                    text,
                    settings.fallback_voice_id,
                    rate=settings.rate,
                    volume=settings.volume,
                    pitch=settings.pitch,
                ):
                    yield "gemini-tts", "audio/mpeg", chunk
                return
            except Exception as exc:
                failures.append(f"gemini-tts ({type(exc).__name__}: {exc})")
        else:
            failures.append("gemini-tts (fallback unavailable: no API key)")
        try:
            async for chunk in self.piper.stream_audio(
                settings.persona,
                text,
                rate=settings.rate,
                volume=settings.volume,
                pitch=settings.pitch,
            ):
                yield "piper-tts", "audio/wav", chunk
            return
        except Exception as exc:
            failures.append(f"piper-tts ({type(exc).__name__}: {exc})")
        raise TTSError("All TTS providers failed: " + "; ".join(failures))
