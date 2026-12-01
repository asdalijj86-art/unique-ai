"""Server-side speech-to-text (Master Plan 1, Phase 11, plan §10).

Provider: **faster-whisper** — a local Whisper model running on CPU,
free, no API key, no audio leaving the machine. The model is
downloaded once from Hugging Face on first use (``small`` by default,
~500 MB; override with ``UNIQUE_AI_WHISPER_MODEL`` — ``tiny`` is
faster but measurably worse on Urdu, ``base`` is smaller and faster
but measurably worse than ``small`` on short Urdu utterances) and cached in the standard
Hugging Face cache directory.

Honest limits, stated here and in ``documentation/voice.md``:
- The first transcription in a fresh environment downloads the
  model; if that download is blocked, :class:`WhisperSTT` raises
  :class:`voice.errors.STTUnavailable` with the exact error and the
  API reports STT as unavailable — transcription is never faked.
- ``tiny`` is fast but its Urdu accuracy is limited; the round-trip
  verification in ``scripts/verify_voice.py`` measures the real
  accuracy on real synthesised Urdu clips and records it. The
  default model is therefore ``small`` (switched from ``base``
  2026-11-30: measured live 70–75% routing vs 30% for ``base``;
  ~5x slower per short utterance in this VM — see
  ``documentation/voice.md``).
- Short Urdu clips are sometimes misdetected as Hindi; transcription
  applies a documented two-pass rule (auto-detect, then a forced
  ``ur`` retry when detection is Hindi, another language, or low
  confidence) — see :func:`_transcribe_with_language_rule`.
"""

from __future__ import annotations

import os
import tempfile
import threading
from dataclasses import dataclass

from voice.errors import STTUnavailable

DEFAULT_MODEL = os.environ.get("UNIQUE_AI_WHISPER_MODEL", "small")
SAMPLE_RATE = 16000


def model_for_profile(profile: str) -> str:
    """Whisper model for a resource ``profile`` (Phase 11, v3 §22).

    Delegates to :func:`performance.profiles.select_whisper_model`;
    an explicit ``UNIQUE_AI_WHISPER_MODEL`` env value always wins.
    The standing default is "small" (Phase 12 voice decision):
    a ``"standard"`` profile selects ``"small"``.
    """
    from performance.profiles import select_whisper_model

    return select_whisper_model(profile, os.environ.get("UNIQUE_AI_WHISPER_MODEL") or None)

# One model per process — loading is expensive (seconds + RAM), so the
# instance is shared and guarded by a lock. Transcription itself is
# also serialised: faster-whisper on CPU is not meaningfully parallel
# for short utterances, and serialising keeps memory bounded.
_MODEL_LOCK = threading.Lock()
_MODEL: object | None = None
_MODEL_NAME: str | None = None
_MODEL_ERROR: str | None = None


@dataclass(frozen=True)
class Transcription:
    """One STT result."""

    text: str
    language: str | None = None
    language_probability: float | None = None
    duration_seconds: float | None = None


def _transcribe_with_language_rule(model, target, initial_prompt: str | None = None) -> Transcription:
    """Transcribe once with auto-detection, then repair the one
    failure mode measured in this VM (see ``documentation/voice.md``
    for the numbers):

    - Short Urdu clips are often misdetected as Hindi (``hi`` — the
      two spoken languages are mutually intelligible, and Whisper
      then emits a garbled English "translation"), or as another
      language with low confidence. In both cases a second pass
      forced to ``ur`` — this app's primary language — recovers
      correct Urdu. English is kept whenever it is detected with
      confidence (``en`` ≥ 0.6), which is the case for real English
      speech (verified: exact round-trip, 0.94 confidence).
    - A second pass that comes back empty never replaces a non-empty
      first pass.
    """
    with _MODEL_LOCK:
        kwargs: dict = {}
        if initial_prompt:
            kwargs["initial_prompt"] = initial_prompt
        segments, info = model.transcribe(target, language=None, **kwargs)
        text = "".join(segment.text for segment in segments).strip()
        language = info.language
        probability = info.language_probability
        needs_retry = (
            language == "hi"
            or language not in ("ur", "en")
            or (probability or 0.0) < 0.6
        )
        if needs_retry:
            segments2, _info2 = model.transcribe(target, language="ur", **kwargs)
            text2 = "".join(segment.text for segment in segments2).strip()
            if text2:
                return Transcription(
                    text=text2,
                    language="ur",
                    language_probability=probability,
                    duration_seconds=info.duration,
                )
        return Transcription(
            text=text,
            language=language,
            language_probability=probability,
            duration_seconds=info.duration,
        )


def _load_model(model_name: str):
    """Load (downloading on first use) and cache the Whisper model."""
    global _MODEL, _MODEL_NAME, _MODEL_ERROR
    with _MODEL_LOCK:
        if _MODEL is not None and _MODEL_NAME == model_name:
            return _MODEL
        if _MODEL_ERROR is not None and _MODEL_NAME == model_name:
            raise STTUnavailable(_MODEL_ERROR)
        try:
            from faster_whisper import WhisperModel
        except Exception as exc:  # pragma: no cover - import failure
            _MODEL_NAME = model_name
            _MODEL_ERROR = f"faster-whisper is not installed: {exc}"
            raise STTUnavailable(_MODEL_ERROR) from exc
        try:
            model = WhisperModel(model_name, device="cpu", compute_type="int8")
        except Exception as exc:
            _MODEL_NAME = model_name
            _MODEL_ERROR = (
                f"Whisper model {model_name!r} could not be loaded: "
                f"{type(exc).__name__}: {exc}"
            )
            raise STTUnavailable(_MODEL_ERROR) from exc
        _MODEL = model
        _MODEL_NAME = model_name
        _MODEL_ERROR = None
        return model


class WhisperSTT:
    """faster-whisper speech-to-text.

    Accepts MP3/WAV bytes (decoded by faster-whisper itself), a file
    path, or raw 16 kHz mono PCM16 (the format the voice WebSocket
    delivers — converted to a float array in-process, no ffmpeg
    needed for this path).
    """

    def __init__(self, model_name: str = DEFAULT_MODEL):
        self.model_name = model_name

    @property
    def available(self) -> bool:
        """True when a model loads. (Loads the model — expensive on
        first call; the API status endpoint uses :func:`describe`
        instead when it only needs a cheap answer.)"""
        try:
            _load_model(self.model_name)
            return True
        except STTUnavailable:
            return False

    def transcribe_pcm(self, pcm: bytes, sample_rate: int = SAMPLE_RATE,
                       initial_prompt: str | None = None) -> Transcription:
        """Transcribe raw 16-bit mono PCM audio."""
        if sample_rate != SAMPLE_RATE:
            raise STTUnavailable(
                f"STT expects {SAMPLE_RATE} Hz PCM, got {sample_rate} Hz."
            )
        if len(pcm) < 2:
            return Transcription(text="")
        model = _load_model(self.model_name)
        try:
            import numpy as np
        except Exception as exc:  # pragma: no cover - numpy ships with faster-whisper
            raise STTUnavailable(f"numpy is required for PCM transcription: {exc}") from exc
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        return _transcribe_with_language_rule(model, audio, initial_prompt)

    def transcribe_bytes(self, audio: bytes, suffix: str = ".mp3",
                         initial_prompt: str | None = None) -> Transcription:
        """Transcribe encoded audio bytes (MP3, WAV, ...).

        faster-whisper decodes through its own audio reader, so no
        external decoder is needed. ``initial_prompt`` (Phase 12 probe)
        is passed through to faster-whisper unchanged; None means no
        prompt, exactly as before.
        """
        if not audio:
            return Transcription(text="")
        model = _load_model(self.model_name)
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as handle:
            handle.write(audio)
            path = handle.name
        try:
            return _transcribe_with_language_rule(model, path, initial_prompt)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def transcribe_file(self, path: str, initial_prompt: str | None = None) -> Transcription:
        """Transcribe an audio file on disk."""
        model = _load_model(self.model_name)
        return _transcribe_with_language_rule(model, path, initial_prompt)


def describe(model_name: str = DEFAULT_MODEL) -> dict:
    """Cheap STT status for ``GET /api/voice/status`` — does NOT load
    the model. ``loaded`` is True only once a transcription has
    actually loaded it in this process; ``load_error`` carries the
    exact failure when a load was attempted and failed."""
    return {
        "provider": "faster-whisper",
        "model": model_name,
        "configured": True,
        "loaded": _MODEL is not None and _MODEL_NAME == model_name,
        "load_error": _MODEL_ERROR if _MODEL_NAME == model_name else None,
        "device": "cpu",
        "note": (
            "Local Whisper model; downloads once from Hugging Face on "
            "first use. No API key, no audio leaves the machine."
        ),
    }
