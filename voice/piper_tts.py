"""Local Piper TTS provider (Master Plan 1, Phase 11, plan §10).

The **working equivalent** that keeps the voice system speaking in
this VM — and the offline fallback everywhere else.

Why it exists
------------
The primary provider, Edge TTS, works on a normal network but its
WebSocket handshake is refused from this VM: the service answers
plain HTTPS fine (the voices list returns 200 with real data) yet
the ``wss://speech.platform.bing.com/.../edge/v1`` upgrade returns
**HTTP 403** — verified with the stock ``edge-tts`` library and with
our own client, with and without compression (see
``documentation/voice.md`` for the exact errors). The Gemini
fallback needs an API key that does not exist here. Piper is a local
neural TTS engine (ONNX, CPU, no key, no network at run time) with
real Urdu voices — male ``ur_PK-fasih-medium`` and female
``ur_PK-aegis_female-medium`` — so the conversation loop, the API and
the dashboard can be verified end-to-end with real speech in this
VM. On a normal network Edge TTS answers first and Piper never runs.

Models are downloaded once from Hugging Face
(``rhasspy/piper-voices``) on first use into
``UNIQUE_AI_PIPER_VOICE_DIR`` (default
``~/.cache/unique-ai/piper-voices``) and cached there. If the
download is blocked, the provider reports itself unavailable with
the exact error — it never fabricates audio.

Output is **WAV** (16-bit PCM, 22050 Hz mono), not MP3: Piper emits
raw PCM and there is no MP3 encoder in the standard library. The
API advertises the format in the ``Content-Type`` (``audio/wav``)
and the dashboard plays the blob the same way it plays MP3.
"""

from __future__ import annotations

import asyncio
import io
import os
import threading
import wave
from collections.abc import AsyncGenerator
from pathlib import Path

from voice.errors import TTSError

PIPER_VOICES = {
    # persona -> (model file stem, human description)
    "unique": ("ur_PK-fasih-medium", "Urdu male voice (Piper, medium)"),
    "unica": ("ur_PK-aegis_female-medium", "Urdu female voice (Piper, medium)"),
}

_PIPER_BASE_URL = (
    "https://huggingface.co/rhasspy/piper-voices/resolve/main/ur/ur_PK"
)

# One loaded voice per process — loading is ~1 s and the ONNX session
# is reusable. Guarded by a lock; synthesis itself runs in a thread
# (``asyncio.to_thread``) because Piper is blocking.
_VOICE_LOCK = threading.Lock()
_VOICES: dict[str, object] = {}
_VOICE_ERRORS: dict[str, str] = {}


def piper_voice_dir() -> Path:
    """Where Piper voice models live (env override or the default cache)."""
    custom = os.environ.get("UNIQUE_AI_PIPER_VOICE_DIR", "").strip()
    if custom:
        return Path(custom)
    return Path.home() / ".cache" / "unique-ai" / "piper-voices"


def _download_voice(stem: str, directory: Path) -> Path:
    """Download a Piper voice (``.onnx`` + ``.onnx.json``) if missing.

    Uses ``httpx`` with the proxy passed explicitly and the system
    TLS context (the same two fixes as ``voice/proxy.py`` — certifi
    does not contain the egress CA, and ``trust_env`` trips over this
    VM's bracketed-IPv6 ``NO_PROXY``). Raises :class:`TTSError` with
    the exact failure when the download cannot complete.
    """
    import httpx

    from voice.proxy import default_ssl_context, resolve_proxy

    directory.mkdir(parents=True, exist_ok=True)
    onnx_path = directory / f"{stem}.onnx"
    json_path = directory / f"{stem}.onnx.json"
    if onnx_path.exists() and json_path.exists() and onnx_path.stat().st_size > 0:
        return onnx_path
    # The hub path is .../ur_PK/<voice>/<quality>/...; derive it from
    # the stem: "ur_PK-fasih-medium" -> voice "fasih", quality "medium".
    _lang, voice, quality = stem.split("-")
    for filename, target in (
        (f"{stem}.onnx", onnx_path),
        (f"{stem}.onnx.json", json_path),
    ):
        url = f"{_PIPER_BASE_URL}/{voice}/{quality}/{filename}"
        try:
            with httpx.Client(
                proxy=resolve_proxy(),
                trust_env=False,
                verify=default_ssl_context(),
                timeout=300.0,
                follow_redirects=True,
            ) as client:
                response = client.get(url)
                response.raise_for_status()
                target.write_bytes(response.content)
        except Exception as exc:
            raise TTSError(
                f"Piper voice {stem!r} could not be downloaded from "
                f"Hugging Face: {type(exc).__name__}: {exc}"
            ) from exc
    if onnx_path.stat().st_size == 0:
        raise TTSError(f"Piper voice {stem!r} downloaded as an empty file.")
    return onnx_path


def _load_voice(persona: str):
    """Load (downloading on first use) and cache a Piper voice."""
    with _VOICE_LOCK:
        if persona in _VOICES:
            return _VOICES[persona]
        if persona in _VOICE_ERRORS:
            raise TTSError(_VOICE_ERRORS[persona])
        stem, _description = PIPER_VOICES[persona]
        try:
            from piper import PiperVoice
        except Exception as exc:  # pragma: no cover - missing dependency
            _VOICE_ERRORS[persona] = f"piper-tts is not installed: {exc}"
            raise TTSError(_VOICE_ERRORS[persona]) from exc
        try:
            path = _download_voice(stem, piper_voice_dir())
            voice = PiperVoice.load(str(path))
        except TTSError:
            raise
        except Exception as exc:
            _VOICE_ERRORS[persona] = (
                f"Piper voice {stem!r} could not be loaded: "
                f"{type(exc).__name__}: {exc}"
            )
            raise TTSError(_VOICE_ERRORS[persona]) from exc
        _VOICES[persona] = voice
        return voice


def _synthesise_wav(persona: str, text: str, rate: float, volume: float) -> bytes:
    """Blocking synthesis: Piper PCM → a complete WAV file in memory.

    ``rate`` maps to Piper's ``length_scale`` (inverse speed:
    faster speech = smaller scale), and ``volume`` maps to Piper's
    own ``SynthesisConfig.volume`` (applied before clipping, so no
    manual gain staging is needed). Piper has no pitch control — the
    pitch argument is accepted by the caller and ignored here
    (documented in ``documentation/voice.md``).
    """
    from piper.config import SynthesisConfig

    voice = _load_voice(persona)
    length_scale = 1.0 / max(0.5, min(2.0, rate))
    # NOTE: the noise scales are deliberately left at Piper's defaults.
    # Zeroing them makes synthesis byte-identical across runs, but the
    # mean-prediction durations speak ~25% faster and Whisper then
    # mangles words ("پاکستان" → "پاکیسا", measured 2026-11-29). The
    # default stochastic durations sound more natural and transcribe
    # better; the cost is that the same text yields slightly different
    # audio each time, so tests assert on key words, not exact bytes.
    config = SynthesisConfig(length_scale=length_scale, volume=volume)
    pcm = bytearray()
    sample_rate = voice.config.sample_rate
    for chunk in voice.synthesize(text, syn_config=config):
        pcm += chunk.audio_int16_bytes
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(bytes(pcm))
    return buffer.getvalue()


class PiperTTSClient:
    """Local Piper TTS (offline fallback provider).

    One client serves both personas — the voice is chosen per call
    from ``PIPER_VOICES``. Yields a single WAV chunk per call (Piper
    synthesises the whole utterance before returning; streaming
    chunk-by-chunk is not how its Python API works, and the utterances
    here are seconds long).
    """

    @property
    def configured(self) -> bool:
        """True when the voice models are already on disk. (False does
        NOT mean unusable — the first synthesis downloads them.)"""
        directory = piper_voice_dir()
        return all(
            (directory / f"{stem}.onnx").exists()
            and (directory / f"{stem}.onnx.json").exists()
            for stem, _ in PIPER_VOICES.values()
        )

    def describe(self) -> dict:
        return {
            "name": "piper-tts",
            "role": "local-fallback",
            "configured": self.configured,
            "needs_key": False,
            "voices": {
                persona: stem for persona, (stem, _) in PIPER_VOICES.items()
            },
            "note": (
                "Local neural TTS, models cached after first download. "
                "Speaks when Edge TTS is unreachable and no Gemini key "
                "is set (this VM)."
                if not self.configured
                else "Local neural TTS, models cached on disk."
            ),
        }

    async def stream_audio(
        self,
        persona: str,
        text: str,
        rate: float = 1.0,
        volume: float = 1.0,
        pitch: float = 1.0,  # accepted, ignored — Piper has no pitch control
    ) -> AsyncGenerator[bytes, None]:
        """Yield one WAV chunk for ``text`` in ``persona``'s Piper voice."""
        if not (text or "").strip():
            raise TTSError("Cannot synthesise empty text.")
        if persona not in PIPER_VOICES:
            raise TTSError(f"Unknown persona {persona!r} for Piper TTS.")
        try:
            wav = await asyncio.to_thread(
                _synthesise_wav, persona, text, rate, volume
            )
        except TTSError:
            raise
        except Exception as exc:
            raise TTSError(
                f"Piper TTS failed: {type(exc).__name__}: {exc}"
            ) from exc
        if not wav:
            raise TTSError("Piper TTS returned empty audio.")
        yield wav
