"""Voice errors (Master Plan 1, Phase 11, plan §10).

Every failure in the voice pipeline carries the provider and the exact
reason, so the API can report it honestly instead of fabricating audio
or a transcript.
"""

from __future__ import annotations


class VoiceError(Exception):
    """Base class for voice-pipeline failures."""


class TTSError(VoiceError):
    """Text-to-speech failed (primary or fallback)."""


class STTUnavailable(VoiceError):
    """Speech-to-text cannot run in this environment (missing model,
    missing dependency, download blocked, ...). The ``detail`` names
    the exact cause."""


class VoiceProviderUnavailable(VoiceError):
    """A named voice provider cannot serve right now — e.g. the Gemini
    TTS fallback without an API key. The message is the honest reason
    the API returns to the caller."""
