"""Voice conversation loop (Master Plan 1, Phase 11, plan §10).

Transport-agnostic state machine — the WebSocket handler in
``backend/main.py`` feeds it 20 ms PCM frames and drains its audio
queue; the browser only ever sees the events below.

States: ``idle`` → ``listening`` → (utterance ends) → transcribe →
brain → ``speaking`` (TTS streams) → ``listening`` again.

Barge-in (interruption): while ``speaking``, a new speech onset
(VAD ``speech_start``) cancels the in-flight TTS task and the queued
audio, drops the reply, and returns to ``listening`` — the user can
talk over the assistant, exactly as the plan requires. An explicit
``interrupt()`` (the dashboard's Stop button / a ``{"type":
"interrupt"}`` message) does the same thing.

The brain is injected as an async callable ``answer(text, persona)
-> str`` so this module never imports the HTTP layer or the Core
Brain — the API layer wires the real brain in, tests inject a stub.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from voice.errors import STTUnavailable
from voice.settings import VoiceSettings
from voice.stt import Transcription, WhisperSTT
from voice.tts import TTSService
from voice.vad import FRAME_BYTES, UtteranceCollector

AnswerFn = Callable[[str, str], Awaitable[str]]


class VoiceSession:
    """One voice conversation (one WebSocket connection)."""

    def __init__(
        self,
        persona: str,
        settings: VoiceSettings,
        stt: WhisperSTT | None = None,
        tts: TTSService | None = None,
        answer: AnswerFn | None = None,
        collector: UtteranceCollector | None = None,
    ):
        self.persona = persona
        self.settings = settings
        self.stt = stt or WhisperSTT()
        self.tts = tts or TTSService()
        self._answer = answer
        self.collector = collector or UtteranceCollector()
        self.state = "idle"
        # Spoken-audio chunks of the reply being spoken, in order:
        # ``(media_type, chunk)`` pairs; ``(media_type, None)`` marks
        # the end of a reply. The WS handler drains this queue and
        # forwards each chunk to the browser.
        self.audio_queue: asyncio.Queue[tuple[str, bytes | None]] = asyncio.Queue()
        self._speak_task: asyncio.Task | None = None
        self._speak_provider = "edge-tts"
        self._speak_media_type = "audio/mpeg"
        # Last TTS failure, if any — the WS handler reports it after
        # the audio queue ends.
        self.last_error: str | None = None
        self._turn = 0  # increments per interruption, so a stale TTS
        # task can never enqueue audio for a turn that was cut off.

    # -- lifecycle ------------------------------------------------------

    def start_listening(self) -> dict:
        """Begin a conversation: state ``listening``, mic live."""
        self.state = "listening"
        return {"type": "state", "state": "listening"}

    async def stop(self) -> dict:
        """End the conversation: cancel any speech, state ``idle``."""
        await self.interrupt()
        self.state = "idle"
        return {"type": "state", "state": "idle"}

    # -- interruption ---------------------------------------------------

    async def interrupt(self) -> bool:
        """Cancel in-flight speech (barge-in / Stop button).

        Returns True when something was actually interrupted.
        """
        interrupted = False
        task, self._speak_task = self._speak_task, None
        if task is not None and not task.done():
            self._turn += 1
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            interrupted = True
        # Drain any audio the cancelled task already queued.
        while not self.audio_queue.empty():
            try:
                self.audio_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            interrupted = True
        if self.state == "speaking":
            self.state = "listening"
        return interrupted

    # -- audio input ----------------------------------------------------

    async def feed_audio(self, frame: bytes) -> list[dict]:
        """Feed one 20 ms PCM frame. Returns the events the caller
        should send to the browser (possibly empty)."""
        events: list[dict] = []
        if len(frame) != FRAME_BYTES:
            # The browser sends exact 20 ms frames; anything else is a
            # protocol error — ignore it rather than crashing the loop.
            return events
        event, utterance = self.collector.feed(frame)
        if event == "speech_start":
            # The dashboard uses this to show live mic activity.
            events.append({"type": "speech_start"})
        if event == "speech_start" and self.state == "speaking":
            # Barge-in: the user started talking over the reply.
            if await self.interrupt():
                events.append({"type": "interrupted"})
                events.append({"type": "state", "state": "listening"})
        if event == "speech_end" and utterance is not None:
            events.extend(await self._handle_utterance(utterance))
        return events

    async def _handle_utterance(self, pcm: bytes) -> list[dict]:
        """STT → brain → speak, for one finished utterance."""
        try:
            result: Transcription = await asyncio.to_thread(
                self.stt.transcribe_pcm, pcm
            )
        except STTUnavailable as exc:
            return [
                {"type": "error", "detail": f"Speech-to-text unavailable: {exc}"},
                {"type": "state", "state": "listening"},
            ]
        text = (result.text or "").strip()
        events: list[dict] = [
            {"type": "transcript", "text": text, "language": result.language}
        ]
        if not text:
            # Silence / noise / unintelligible — nothing to answer.
            events.append({"type": "state", "state": "listening"})
            return events
        if self._answer is None:
            events.append(
                {
                    "type": "error",
                    "detail": "No brain is wired to this voice session.",
                }
            )
            return events
        reply = await self._answer(text, self.persona)
        events.append({"type": "reply", "text": reply, "persona": self.persona})
        self.state = "speaking"
        events.append({"type": "state", "state": "speaking"})
        self._turn += 1
        turn = self._turn
        self._speak_task = asyncio.create_task(self._speak(reply, turn))
        return events

    async def _speak(self, text: str, turn: int) -> None:
        """Stream TTS audio for ``text`` into the audio queue.

        Ends the queue with ``None`` (end-of-reply marker) and returns
        the session to ``listening`` — unless this turn was interrupted,
        in which case it just stops.
        """
        try:
            async for provider, media_type, chunk in self.tts.synthesize(self.settings, text):
                if turn != self._turn:
                    return  # superseded by an interruption
                self._speak_provider = provider
                self._speak_media_type = media_type
                await self.audio_queue.put((media_type, chunk))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if turn == self._turn:
                await self.audio_queue.put((self._speak_media_type, None))
                # Surface the failure as an event via a side channel:
                # the handler polls last_error after the queue ends.
                self.last_error = str(exc)
                self.state = "listening"
            return
        if turn == self._turn:
            await self.audio_queue.put((self._speak_media_type, None))
            self.state = "listening"
            self._speak_task = None

    # -- introspection --------------------------------------------------

    @property
    def speak_provider(self) -> str:
        """Which provider spoke the current/last reply."""
        return self._speak_provider

    @property
    def speak_media_type(self) -> str:
        """Media type of the current/last reply's audio."""
        return self._speak_media_type
