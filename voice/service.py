"""Voice service facade (Master Plan 1, Phase 11, plan §10).

One place for the API layer to ask about voice: provider status,
per-persona settings (loaded from / stored to the preferences table),
one-shot synthesis, and new conversation sessions. Keeps
``backend/main.py`` thin — it only maps HTTP/WebSocket to these calls.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

from personalities.definitions import get_persona, list_personas
from voice.session import AnswerFn, VoiceSession
from voice.settings import VoiceSettings, load_voice_settings, validate_settings
from voice.stt import WhisperSTT, describe as describe_stt
from voice.tts import TTSService


class VoiceService:
    """Stateless facade — settings live in the caller's preference dict."""

    def __init__(
        self,
        tts: TTSService | None = None,
        stt: WhisperSTT | None = None,
    ):
        self.tts = tts or TTSService()
        self.stt = stt or WhisperSTT()

    # -- status ---------------------------------------------------------

    def status(self, prefs: dict[str, str] | None = None) -> dict:
        """Everything ``GET /api/voice/status`` returns (no secrets)."""
        prefs = prefs or {}
        personas = []
        for definition in list_personas():
            settings = load_voice_settings(definition.name, prefs)
            voice = definition.voice
            assert voice is not None
            personas.append(
                {
                    "name": definition.name,
                    "display_name": definition.display_name,
                    "gender": definition.gender,
                    "voice_id": voice.voice_id,
                    "provider": voice.provider,
                    "language": voice.language,
                    "fallback_provider": voice.fallback_provider,
                    "fallback_voice_id": voice.fallback_voice_id,
                    "rate": settings.rate,
                    "volume": settings.volume,
                    "pitch": settings.pitch,
                }
            )
        return {
            "tts_providers": self.tts.describe_providers(),
            "stt": describe_stt(self.stt.model_name),
            "vad": {
                "type": "energy-based",
                "sample_rate_hz": 16000,
                "frame_ms": 20,
                "note": "Local RMS-energy VAD; no key, no model download.",
            },
            "transport": {
                "type": "websocket",
                "audio_format": "16 kHz mono PCM16",
                "note": (
                    "Browser mic via getUserMedia, streamed over "
                    "WebSocket. No WebRTC peer connection — see "
                    "documentation/voice.md for the decision."
                ),
            },
            "personas": personas,
            "microphone": {
                "note": (
                    "Microphone permission is reported by the browser "
                    "at run time (granted / denied / no device); the "
                    "server cannot observe it."
                )
            },
        }

    # -- settings -------------------------------------------------------

    def get_settings(self, persona: str, prefs: dict[str, str] | None = None) -> VoiceSettings:
        """Effective settings for ``persona`` (stored prefs over defaults)."""
        return load_voice_settings(persona, prefs)

    def update_settings(
        self,
        persona: str,
        prefs: dict[str, str] | None = None,
        rate: float | None = None,
        volume: float | None = None,
        pitch: float | None = None,
    ) -> VoiceSettings:
        """New effective settings after applying the given overrides.

        Validates first (ValueError on out-of-range). The caller
        persists ``settings.to_prefs()`` through the preferences table.
        """
        current = load_voice_settings(persona, prefs)
        new = VoiceSettings(
            persona=current.persona,
            rate=rate if rate is not None else current.rate,
            volume=volume if volume is not None else current.volume,
            pitch=pitch if pitch is not None else current.pitch,
        )
        validate_settings(new.rate, new.volume, new.pitch)
        return new

    # -- one-shot synthesis ---------------------------------------------

    async def synthesize(
        self, settings: VoiceSettings, text: str
    ) -> AsyncGenerator[tuple[str, str, bytes], None]:
        """Yield ``(provider, media_type, audio_chunk)`` — see TTSService."""
        async for provider, media_type, chunk in self.tts.synthesize(settings, text):
            yield provider, media_type, chunk

    # -- conversation sessions ------------------------------------------

    def new_session(
        self,
        persona: str,
        prefs: dict[str, str] | None = None,
        answer: AnswerFn | None = None,
    ) -> VoiceSession:
        """A conversation loop for ``persona`` with its live settings."""
        get_persona(persona)  # raises ValueError for an unknown persona
        settings = load_voice_settings(persona, prefs)
        return VoiceSession(
            persona=persona, settings=settings, stt=self.stt, tts=self.tts, answer=answer
        )
