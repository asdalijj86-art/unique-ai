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
import time
from collections.abc import Awaitable, Callable

from voice.errors import STTUnavailable
from voice.settings import VoiceSettings
from voice.stt import Transcription, WhisperSTT
from voice.tts import TTSService
from voice.vad import FRAME_BYTES, UtteranceCollector
from voice.wakeword import detect_wake_word, strip_wake_word

AnswerFn = Callable[[str, str], Awaitable[str]]
# A voice-command handler: ``async (text) -> dict | None``. It returns
# ``{"reply": str, "event": {...}}`` when the utterance was a command
# (the session speaks the reply and emits the event, and the brain is
# NOT called), or None for ordinary conversation. The API layer wires
# the real handler (alarm create, persona switch, search, open panel);
# tests inject a stub.
CommandFn = Callable[[str], Awaitable[dict | None]]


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
        # Phase 7 (v3 §7/§8, T-11/T-13/T-30):
        wake_word_enabled: bool = False,
        wake_word_persona: str = "",
        command_handler: CommandFn | None = None,
        # Barge-in hardening (T-13): how many CONSECUTIVE speech frames
        # must arrive while speaking before the reply is cut. One frame
        # is a blip — laptop echo of the reply's own audio, a click, a
        # cough — and must not interrupt. Three frames (60 ms) of
        # sustained speech is a person talking over the assistant.
        barge_in_min_frames: int = 3,
        # Half-spoken guard (T-13): a short transcript whose STT
        # confidence is below this is a fragment, not a turn — the
        # session asks the user to repeat instead of answering it as
        # if it were complete. None confidence (stub STT) is never
        # treated as a fragment.
        min_confidence: float = 0.35,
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
        # -- Phase 7: wake word + commands + barge-in measurement ----
        self.wake_word_enabled = wake_word_enabled
        self.wake_word_persona = wake_word_persona
        # True while the session is waiting for "Hey Unique" (armed
        # and no wake word heard yet this turn).
        self._waiting_for_wake = wake_word_enabled
        self._command_handler = command_handler
        self.barge_in_min_frames = max(1, barge_in_min_frames)
        self.min_confidence = min_confidence
        self._barge_in_frames = 0
        self._barge_in_started_at: float | None = None
        # Last measured barge-in latency (ms, speech onset -> TTS
        # stopped) and the count of interruptions this session.
        self.last_interrupt_latency_ms: float | None = None
        self.interruptions = 0

    # -- lifecycle ------------------------------------------------------

    def set_wake_word_enabled(self, enabled: bool) -> dict:
        """Arm/disarm the wake word mid-call (the PWA's toggle).

        Arming returns to ``waiting_for_wake``; disarming returns to
        plain ``listening`` (every utterance is answered). This is
        session-only — the stored preference changes through the
        wake-word API endpoint, not here.
        """
        self.wake_word_enabled = bool(enabled)
        self._waiting_for_wake = self.wake_word_enabled
        self.state = "waiting_for_wake" if self._waiting_for_wake else "listening"
        return {"type": "state", "state": self.state}

    def start_listening(self) -> dict:
        """Begin a conversation: state ``listening``, mic live.

        With the wake word armed, the state is ``waiting_for_wake`` —
        the session transcribes but answers nothing until "Hey Unique"
        is heard (T-11)."""
        self._waiting_for_wake = self.wake_word_enabled
        self.state = "waiting_for_wake" if self._waiting_for_wake else "listening"
        return {"type": "state", "state": self.state}

    async def stop(self) -> dict:
        """End the conversation: cancel any speech, state ``idle``."""
        await self.interrupt()
        self._barge_in_frames = 0
        self._barge_in_started_at = None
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
        if interrupted:
            self.interruptions += 1
        self._barge_in_frames = 0
        self._barge_in_started_at = None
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
        if self.state == "speaking":
            # Barge-in, hardened against laptop echo (T-13): the reply's
            # own audio leaking back through the mic is a short blip,
            # not sustained speech. Only N CONSECUTIVE speech frames
            # cut the reply; a shorter burst — or a burst broken by
            # silence — resets the counter.
            if self.collector.last_frame_speech:
                if self._barge_in_frames == 0:
                    self._barge_in_started_at = time.monotonic()
                self._barge_in_frames += 1
                if self._barge_in_frames >= self.barge_in_min_frames:
                    started_at = self._barge_in_started_at
                    if await self.interrupt():
                        if started_at is not None:
                            self.last_interrupt_latency_ms = round(
                                (time.monotonic() - started_at) * 1000, 1
                            )
                        events.append(
                            {
                                "type": "interrupted",
                                "latency_ms": self.last_interrupt_latency_ms,
                            }
                        )
                        events.append({"type": "state", "state": "listening"})
            else:
                self._barge_in_frames = 0
                self._barge_in_started_at = None
        if event == "speech_end" and utterance is not None:
            events.extend(await self._handle_utterance(utterance))
        return events

    async def _handle_utterance(self, pcm: bytes) -> list[dict]:
        """STT → (wake word / command / brain) → speak, for one utterance."""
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
            events.append({"type": "state", "state": self._resting_state()})
            return events
        # -- Phase 7: wake word (T-11) ----------------------------------
        # While waiting for the wake word, only the wake word itself
        # wakes the session. Anything else is transcribed (the user
        # sees it) and ignored — no brain turn, no recording kept.
        if self._waiting_for_wake:
            if not detect_wake_word(text, armed=True):
                events.append({"type": "state", "state": "waiting_for_wake"})
                return events
            self._waiting_for_wake = False
            self.state = "listening"
            events.append({"type": "wake_word_detected", "persona": self.persona})
            remainder = strip_wake_word(text, armed=True)
            if not remainder:
                # Only the wake word was spoken — prompt, don't answer
                # an empty turn.
                events.append({"type": "state", "state": "listening"})
                return events
            text = remainder
            events.append({"type": "transcript", "text": text, "language": result.language})
        # -- Phase 7: half-spoken guard (T-13) ---------------------------
        # A short, low-confidence transcript is a fragment — a word cut
        # off mid-sentence, not a turn. Ask the user to repeat instead
        # of answering it as if it were complete. A fluent-sounding
        # half sentence cannot be distinguished from a complete one;
        # that limit is documented in documentation/voice.md.
        confidence = result.language_probability
        if (
            confidence is not None
            and confidence < self.min_confidence
            and len(text) <= 6
        ):
            events.append(
                {
                    "type": "unclear",
                    "detail": "I only caught part of that — could you say it again?",
                }
            )
            events.append({"type": "state", "state": self._resting_state()})
            return events
        # -- Phase 7: scripted voice commands (T-30) --------------------
        # A command executes its action; the brain is never called for
        # it, so a command can never produce a second, chatted reply.
        if self._command_handler is not None:
            command = await self._command_handler(text)
            if command is not None:
                reply = str(command.get("reply", ""))
                event = command.get("event") or {}
                if event:
                    events.append({"type": "command", **event})
                if reply:
                    events.append(
                        {"type": "reply", "text": reply, "persona": self.persona}
                    )
                    self.state = "speaking"
                    events.append({"type": "state", "state": "speaking"})
                    self._turn += 1
                    turn = self._turn
                    self._speak_task = asyncio.create_task(self._speak(reply, turn))
                else:
                    events.append({"type": "state", "state": self._resting_state()})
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

    def _resting_state(self) -> str:
        """The state to return to after an unanswered utterance: back to
        waiting for the wake word when armed, else listening."""
        if self.wake_word_enabled:
            self._waiting_for_wake = True
            self.state = "waiting_for_wake"
            return "waiting_for_wake"
        self.state = "listening"
        return "listening"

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
                self._resting_state()
            return
        if turn == self._turn:
            await self.audio_queue.put((self._speak_media_type, None))
            # Back to waiting for the wake word when armed (T-11),
            # else listening — the next turn starts from there.
            self._resting_state()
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
