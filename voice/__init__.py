"""UNIQUE AI voice package (Master Plan 1, Phase 11, plan §10).

Real voice conversation system:

- :mod:`voice.edge_tts_client` — Microsoft Edge TTS (free, no key) as
  the primary TTS provider, streaming MP3 over its WebSocket API.
- :mod:`voice.tts` — TTS service + fallback chain (Gemini TTS is the
  configured fallback; without ``GEMINI_API_KEY`` it honestly reports
  "fallback unavailable: no API key" instead of pretending).
- :mod:`voice.piper_tts` — local Piper TTS (offline, no key), the
  fallback that actually speaks in this VM, where Edge TTS's
  WebSocket handshake is refused with HTTP 403.
- :mod:`voice.stt` — server-side speech-to-text via faster-whisper
  (local model, CPU, no key).
- :mod:`voice.vad` — energy-based voice activity detection (no key,
  no extra dependency) + utterance collection.
- :mod:`voice.session` — the conversation loop state machine:
  listen → transcribe → brain → speak, with barge-in interruption.
- :mod:`voice.settings` — per-persona speed / volume / pitch settings,
  persisted through the preferences table by the API layer, plus the
  Phase 13 discrete ``muted`` control (muted = no audio output path).
- :mod:`voice.lipsync` — Phase 13: deterministic grapheme-to-viseme
  timeline (Urdu + English) returned as metadata alongside TTS audio.
- :mod:`voice.expressions` — Phase 13: facial-expression state
  machine (emotion -> brow/eyes/mouth/head pose, keyword sentiment).

No robotic placeholder audio is used anywhere: synthesis always comes
from a real provider, and when no provider can serve, the API answers
502 naming the provider and the reason instead of playing a beep.

WebRTC decision (plan §10 says "use WebRTC where appropriate"): the
browser leg is ``getUserMedia`` + WebSocket audio streaming, NOT a full
WebRTC peer connection — see ``documentation/voice.md`` for the
reasoning. A future WebRTC leg would only change the transport; the
STT / brain / TTS pipeline behind it stays the same.
"""

from __future__ import annotations

from voice.errors import STTUnavailable, TTSError, VoiceError, VoiceProviderUnavailable
from voice.settings import VoiceSettings, load_voice_settings
from voice.vad import EnergyVAD, UtteranceCollector

__all__ = [
    "EnergyVAD",
    "STTUnavailable",
    "TTSError",
    "UtteranceCollector",
    "VoiceError",
    "VoiceProviderUnavailable",
    "VoiceSettings",
    "load_voice_settings",
]
