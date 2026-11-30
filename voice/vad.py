"""Energy-based voice activity detection (Master Plan 1, Phase 11, plan §10).

No key, no extra dependency, no model download: speech is detected
from short-time frame energy, which is the honest, standard approach
for a local VAD on this stack (``webrtcvad`` would add a native
dependency for the same job on clean 16 kHz audio, and the plan only
requires VAD — not a specific library).

Audio format everywhere in the voice pipeline: **16 kHz, mono,
16-bit little-endian PCM** — the format the browser sends over the
WebSocket and the format faster-whisper transcribes natively.

How it works
------------
- Audio is sliced into 20 ms frames (320 samples @ 16 kHz).
- A frame is "speech" when its RMS energy exceeds an adaptive
  threshold: the threshold tracks the background-noise floor
  (a slow moving average of quiet-frame energy) with a fixed
  multiple on top, so a quiet room and a noisy room both work.
- :class:`UtteranceCollector` turns the frame stream into
  utterances: speech starts an utterance, and ``silence_ms`` of
  continuous quiet after speech ends it (the utterance PCM is then
  handed to STT). A ``max_ms`` cap ends over-long utterances so a
  stuck microphone cannot grow memory without bound.
"""

from __future__ import annotations

import array
import math

SAMPLE_RATE = 16000
FRAME_MS = 20
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000  # 320
FRAME_BYTES = FRAME_SAMPLES * 2  # 16-bit PCM


class EnergyVAD:
    """Frame-level speech / silence classification by RMS energy."""

    def __init__(
        self,
        sample_rate: int = SAMPLE_RATE,
        frame_ms: int = FRAME_MS,
        # A frame is speech when its RMS exceeds noise_floor * ratio.
        speech_ratio: float = 4.0,
        # Absolute floor so digital silence never counts as speech.
        min_rms: float = 120.0,
        # How fast the noise-floor estimate follows quiet frames.
        noise_adapt: float = 0.05,
    ) -> None:
        self.sample_rate = sample_rate
        self.frame_samples = sample_rate * frame_ms // 1000
        self.frame_bytes = self.frame_samples * 2
        self.speech_ratio = speech_ratio
        self.min_rms = min_rms
        self.noise_adapt = noise_adapt
        self.noise_floor = 200.0  # starting estimate of room RMS

    @staticmethod
    def frame_rms(frame: bytes) -> float:
        """RMS energy of one 16-bit PCM frame."""
        if len(frame) < 2:
            return 0.0
        samples = array.array("h")
        samples.frombytes(frame[: len(frame) - (len(frame) % 2)])
        if not samples:
            return 0.0
        total = 0
        for value in samples:
            total += value * value
        return math.sqrt(total / len(samples))

    def is_speech(self, frame: bytes) -> bool:
        """True when ``frame`` (one 20 ms PCM frame) looks like speech.

        Quiet frames also update the noise-floor estimate, so the
        detector adapts to the room instead of using a fixed level.
        """
        rms = self.frame_rms(frame)
        threshold = max(self.noise_floor * self.speech_ratio, self.min_rms)
        if rms < threshold:
            # Quiet frame: track the room noise.
            self.noise_floor = (
                (1.0 - self.noise_adapt) * self.noise_floor
                + self.noise_adapt * max(rms, 1.0)
            )
            return False
        return True


class UtteranceCollector:
    """Collects VAD frames into complete utterances.

    Feed 20 ms PCM frames with :meth:`feed`; it returns ``"speech_start"``
    on the first speech frame, ``"speech_end"`` + the utterance PCM
    (bytes) when silence ends an utterance, and ``None`` otherwise.
    A long utterance is cut at ``max_ms`` and returned as-is.
    """

    def __init__(
        self,
        vad: EnergyVAD | None = None,
        silence_ms: int = 800,
        max_ms: int = 30_000,
        min_speech_ms: int = 200,
    ) -> None:
        self.vad = vad or EnergyVAD()
        self.silence_frames = max(1, silence_ms // FRAME_MS)
        self.max_frames = max(1, max_ms // FRAME_MS)
        self.min_speech_frames = max(1, min_speech_ms // FRAME_MS)
        self._buffer = bytearray()
        self._speech_frames = 0
        self._silence_frames = 0
        self._in_speech = False
        self._pending = bytearray()  # pre-speech audio (leading context)
        # Phase 7 (v3 §7, T-13): whether the LAST frame fed was speech
        # by the VAD's verdict. The session's barge-in hardening counts
        # CONSECUTIVE speech frames — silence inside an utterance must
        # not count — so it reads this, not ``in_speech`` (which stays
        # True through the trailing silence of an utterance).
        self.last_frame_speech = False

    def feed(self, frame: bytes) -> tuple[str, bytes | None]:
        """Feed one 20 ms PCM frame.

        Returns ``(event, utterance_pcm)`` where ``event`` is
        ``"speech_start"``, ``"speech_end"`` or ``""`` (no event).
        ``utterance_pcm`` is set only with ``"speech_end"``.
        """
        if len(frame) != FRAME_BYTES:
            # Tolerate a short final frame by padding with silence;
            # drop anything longer than a frame (a protocol error the
            # caller should not be able to cause — the browser sends
            # exact 20 ms frames).
            if len(frame) < FRAME_BYTES:
                frame = frame + b"\x00" * (FRAME_BYTES - len(frame))
            else:
                frame = frame[:FRAME_BYTES]
        speech = self.vad.is_speech(frame)
        self.last_frame_speech = speech
        if not self._in_speech:
            if speech:
                self._in_speech = True
                self._speech_frames = 1
                self._silence_frames = 0
                self._buffer = bytearray(self._pending)
                self._buffer += frame
                self._pending = bytearray()
                return "speech_start", None
            # Keep up to 300 ms of pre-speech audio so the start of a
            # word is never clipped.
            self._pending += frame
            max_pending = FRAME_BYTES * 15
            if len(self._pending) > max_pending:
                del self._pending[: len(self._pending) - max_pending]
            return "", None
        # In speech.
        self._buffer += frame
        if speech:
            self._speech_frames += 1
            self._silence_frames = 0
        else:
            self._silence_frames += 1
        if self._speech_frames >= self.max_frames:
            return self._finish_utterance()
        if self._silence_frames >= self.silence_frames:
            if self._speech_frames < self.min_speech_frames:
                # Too short to be speech (a click / tap) — discard.
                self._reset()
                return "", None
            return self._finish_utterance()
        return "", None

    def _finish_utterance(self) -> tuple[str, bytes | None]:
        utterance = bytes(self._buffer)
        self._reset()
        return "speech_end", utterance

    def _reset(self) -> None:
        self._buffer = bytearray()
        self._speech_frames = 0
        self._silence_frames = 0
        self._in_speech = False
        self._pending = bytearray()

    @property
    def in_speech(self) -> bool:
        return self._in_speech
