"""Voice service facade (Master Plan 1, Phase 11, plan §10).

One place for the API layer to ask about voice: provider status,
per-persona settings (loaded from / stored to the preferences table),
one-shot synthesis, and new conversation sessions. Keeps
``backend/main.py`` thin — it only maps HTTP/WebSocket to these calls.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

from personalities.definitions import get_persona, list_personas
from voice.offline import describe_offline
from voice.session import AnswerFn, CommandFn, VoiceSession
from voice.settings import VoiceSettings, load_voice_settings, validate_settings
from voice.stt import WhisperSTT, describe as describe_stt
from voice.tts import TTSService
from voice.wakeword import (
    WAKE_WORD,
    WakeWordConfig,
    load_wake_word_config,
)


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
            # Phase 7 (v3 §8/§18, T-11): wake word + offline matrix.
            "wake_word": {
                "phrase": WAKE_WORD,
                "enabled": load_wake_word_config(prefs).enabled,
                "persona": load_wake_word_config(prefs).persona,
                "note": (
                    "Fixed wake word for BOTH assistants (user ruling). "
                    "Detection runs locally on the transcribed text; no "
                    "audio is stored and nothing is recorded without "
                    "microphone permission."
                ),
            },
            "offline": describe_offline(self),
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

    # -- wake word (Phase 7, v3 §8) ------------------------------------

    def get_wake_word_config(
        self, prefs: dict[str, str] | None = None
    ) -> WakeWordConfig:
        """Effective wake-word config for the user."""
        return load_wake_word_config(prefs)

    def update_wake_word_config(
        self,
        prefs: dict[str, str] | None = None,
        enabled: bool | None = None,
        persona: str | None = None,
    ) -> WakeWordConfig:
        """New effective wake-word config after applying the overrides.

        Validates first (ValueError on bad input). The caller persists
        ``config.to_prefs()`` through the preferences table.
        """
        current = load_wake_word_config(prefs)
        if enabled is not None and not isinstance(enabled, bool):
            raise ValueError("'enabled' must be true or false.")
        if persona is not None:
            persona = persona.strip().lower()
            if persona not in ("unique", "unica", ""):
                raise ValueError("'persona' must be 'unique', 'unica' or empty.")
        return WakeWordConfig(
            enabled=enabled if enabled is not None else current.enabled,
            persona=persona if persona is not None else current.persona,
        )

    def offline_capabilities(self) -> dict:
        """The v3 §18 offline matrix (see ``voice/offline.py``)."""
        return describe_offline(self)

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
        command_handler: CommandFn | None = None,
    ) -> VoiceSession:
        """A conversation loop for ``persona`` with its live settings.

        The wake-word state comes from the user's stored config: when
        enabled, the session starts waiting for "Hey Unique" instead
        of answering every utterance.
        """
        get_persona(persona)  # raises ValueError for an unknown persona
        settings = load_voice_settings(persona, prefs)
        wake = load_wake_word_config(prefs)
        return VoiceSession(
            persona=persona,
            settings=settings,
            stt=self.stt,
            tts=self.tts,
            answer=answer,
            wake_word_enabled=wake.enabled,
            wake_word_persona=wake.persona,
            command_handler=command_handler,
        )
