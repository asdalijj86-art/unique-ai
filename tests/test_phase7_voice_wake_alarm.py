"""Master Plan 2 v3, Phase 7 tests — voice, wake word, alarm, offline.

Covers the test-matrix entries Phase 7 builds:
- T-11 wake-word identification (detection logic, config API, session
  arming, mic-off/no-permission behaviour).
- T-12 voice accuracy (locked voices per persona on the v1 surface,
  per-persona settings, synthesize routing + honest 502).
- T-13 VAD + barge-in (echo-hardened interruption, latency < 1 s,
  fresh-turn/no-double-reply, half-spoken guard).
- T-21 alarm (Urdu/English parsing, clarification before saving,
  create/due/fire/dismiss/cancel, offline firing, Master Lock).
- T-30 voice commands (open studio, set alarm, search, switch
  assistant; a mention is not a command).
- T-31 Piper offline (real local synthesis with the network blocked).
- T-32 Whisper offline (real local transcription with the network
  blocked, Piper audio as the source).

Live tests use the models already cached in this VM (Piper voices in
``~/.cache/unique-ai/piper-voices``, Whisper ``base`` in the Hugging
Face cache) and are skipped — never faked — when a model cannot load.
Network-off proof: the live offline tests monkeypatch the network
(``socket.create_connection`` / ``socket.socket.connect`` / httpx) to
raise, so any network attempt fails the test instead of silently
succeeding.
"""

from __future__ import annotations

import asyncio
import io
import math
import socket
import struct
import wave
from datetime import datetime, timezone

import pytest

from database.migrations import apply_migrations, get_schema_version
from voice.alarm import (
    AlarmParseResult,
    next_fire_time,
    parse_alarm_text,
)
from voice.commands import parse_voice_command
from voice.errors import TTSError
from voice.session import VoiceSession
from voice.settings import load_voice_settings
from voice.stt import DEFAULT_MODEL, Transcription, WhisperSTT
from voice.tts import TTSService
from voice.vad import FRAME_BYTES
from voice.wakeword import detect_wake_word, strip_wake_word


# ----------------------------------------------------------------------
# helpers (same small set as tests/test_voice.py — this file is new, so
# it carries its own; no old test file is touched)
# ----------------------------------------------------------------------

def _run(coro_fn):
    """Run an async test without pytest-asyncio (not a project dep)."""
    import functools

    @functools.wraps(coro_fn)
    def wrapper(*args, **kwargs):
        return asyncio.run(coro_fn(*args, **kwargs))

    return wrapper


def _register_and_login(client, username="owner", password="Password123"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


def _guest_headers(client):
    _register_and_login(client, "owner")
    return _register_and_login(client, "guest", "Password123")


def _agent_headers(client, agent="NOVA"):
    return {**_owner_headers(client), "X-Agent-Name": agent}


def _tone_frame(amplitude: int = 8000, freq: float = 440.0) -> bytes:
    samples = [
        int(amplitude * math.sin(2 * math.pi * freq * i / 16000))
        for i in range(320)
    ]
    return struct.pack("<320h", *samples)


def _silence_frame() -> bytes:
    return b"\x00" * FRAME_BYTES


def _lock(client, headers):
    assert client.post(
        "/api/security/emergency-stop", json={"confirm": True}, headers=headers
    ).status_code == 200


def _unlock(client, headers):
    assert client.post(
        "/api/security/unlock", json={"confirm": True}, headers=headers
    ).status_code == 200


class _StubSTT:
    def __init__(self, text="What is the capital of France?", probability=None):
        self.text = text
        self.probability = probability

    def transcribe_pcm(self, pcm):
        return Transcription(
            text=self.text, language="en", language_probability=self.probability
        )


class _HoldingTTS:
    """Yields one chunk, then waits until released (holds 'speaking')."""

    def __init__(self):
        self.started = asyncio.Event()
        self.released = asyncio.Event()

    async def synthesize(self, settings, text):
        yield "edge-tts", "audio/mpeg", b"fake-chunk-1"
        self.started.set()
        await self.released.wait()
        yield "edge-tts", "audio/mpeg", b"fake-chunk-2"


async def _drive_utterance(session, tone_frames=15, silence_frames=45):
    """Feed speech then silence until a transcript appears (or not)."""
    events = []
    for _ in range(tone_frames):
        events += await session.feed_audio(_tone_frame())
    for _ in range(silence_frames):
        events += await session.feed_audio(_silence_frame())
        if any(e["type"] == "transcript" for e in events):
            break
    return events


# ----------------------------------------------------------------------
# T-11 — wake word: detection logic
# ----------------------------------------------------------------------

def test_wake_word_detects_latin_and_urdu():
    assert detect_wake_word("Hey Unique")
    assert detect_wake_word("Hey Unique, set an alarm")
    assert detect_wake_word("please, Hey Unique, what time is it?")
    assert detect_wake_word("ہے یونیک")
    assert detect_wake_word("ہے یونیک، الارم لگا دو")
    assert detect_wake_word("HEY UNIQUE!")


@pytest.mark.parametrize(
    "background",
    [
        "hey you, unique idea",
        "hey",
        "unique",
        "hello unique",
        "uniquely yours",
        "hey, you are unique",
        "tell unique about the meeting",
        "یونیک",
        "ہے",
        "یہ ایک یونیک خیال ہے",
    ],
)
def test_wake_word_rejects_background_conversation(background):
    assert detect_wake_word(background) is False


def test_wake_word_strip_returns_remainder():
    assert strip_wake_word("Hey Unique, set an alarm") == "set an alarm"
    assert strip_wake_word("Hey Unique") == ""
    assert strip_wake_word("ہے یونیک، الارم لگا دو") == "الارم لگا دو"


def test_wake_word_config_api_round_trip(client):
    owner = _owner_headers(client)
    assert client.get("/api/v1/voice/wake-word").status_code == 401
    assert client.get("/api/v1/voice/wake-word", headers=_guest_headers(client)).status_code == 403
    body = client.get("/api/v1/voice/wake-word", headers=owner).json()
    assert body == {"wake_word": "Hey Unique", "enabled": False, "persona": ""}
    updated = client.post(
        "/api/v1/voice/wake-word", headers=owner,
        json={"enabled": True, "persona": "unica"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json() == {"wake_word": "Hey Unique", "enabled": True, "persona": "unica"}
    assert client.get("/api/v1/voice/wake-word", headers=owner).json()["enabled"] is True
    # Bad input is 400, not 422.
    assert client.post("/api/v1/voice/wake-word", headers=owner, json={"persona": "danial"}).status_code == 400
    assert client.post("/api/v1/voice/wake-word", headers=owner, json={"enabled": "yes"}).status_code == 400
    assert client.post("/api/v1/voice/wake-word", headers=owner, json={}).status_code == 400
    # The phrase itself is fixed — it can never be renamed via the API.
    assert client.get("/api/v1/voice/wake-word", headers=owner).json()["wake_word"] == "Hey Unique"


def test_wake_word_agent_context_is_refused(client):
    headers = _agent_headers(client, "NOVA")
    assert client.post(
        "/api/v1/voice/wake-word", headers=headers, json={"enabled": True}
    ).status_code == 403


# ----------------------------------------------------------------------
# T-11 — wake word: session behaviour (mic-off / armed states)
# ----------------------------------------------------------------------

@_run
async def test_wake_word_session_ignores_non_wake_utterances():
    """Armed: background speech is transcribed and ignored — the brain
    is never called, and the session stays waiting for the wake word."""
    calls = []

    async def answer(text, persona):
        calls.append(text)
        return "should not happen"

    session = VoiceSession(
        persona="unica",
        settings=load_voice_settings("unica"),
        stt=_StubSTT("what time is it"),
        tts=_HoldingTTS(),
        answer=answer,
        wake_word_enabled=True,
    )
    assert session.start_listening() == {"type": "state", "state": "waiting_for_wake"}
    events = await _drive_utterance(session)
    assert calls == []
    assert not any(e["type"] == "reply" for e in events)
    assert session.state == "waiting_for_wake"


@_run
async def test_wake_word_session_wakes_and_answers_command_in_one_turn():
    calls = []

    async def answer(text, persona):
        calls.append(text)
        return "It is seven in the morning."

    session = VoiceSession(
        persona="unica",
        settings=load_voice_settings("unica"),
        stt=_StubSTT("Hey Unique, what time is it"),
        tts=_HoldingTTS(),
        answer=answer,
        wake_word_enabled=True,
    )
    session.start_listening()
    events = await _drive_utterance(session)
    assert any(e["type"] == "wake_word_detected" for e in events)
    # The wake phrase is stripped: the brain hears the request only.
    assert calls == ["what time is it"]
    assert any(e["type"] == "reply" for e in events)
    await session.stop()


@_run
async def test_wake_word_bare_phrase_prompts_instead_of_answering():
    calls = []

    async def answer(text, persona):
        calls.append(text)
        return "should not happen"

    session = VoiceSession(
        persona="unica",
        settings=load_voice_settings("unica"),
        stt=_StubSTT("Hey Unique"),
        tts=_HoldingTTS(),
        answer=answer,
        wake_word_enabled=True,
    )
    session.start_listening()
    events = await _drive_utterance(session)
    assert calls == []
    assert any(e["type"] == "wake_word_detected" for e in events)
    assert session.state == "listening"
    await session.stop()


@_run
async def test_wake_word_disabled_session_answers_every_utterance():
    """Mic-off / wake-word-off: no waiting state, every utterance is a
    normal turn. (The mic itself is a browser control — with no open
    socket there is no listening at all; see documentation/voice.md.)"""
    calls = []

    async def answer(text, persona):
        calls.append(text)
        return "Paris."

    session = VoiceSession(
        persona="unica",
        settings=load_voice_settings("unica"),
        stt=_StubSTT("What is the capital of France?"),
        tts=_HoldingTTS(),
        answer=answer,
        wake_word_enabled=False,
    )
    assert session.start_listening() == {"type": "state", "state": "listening"}
    await _drive_utterance(session)
    assert calls == ["What is the capital of France?"]
    await session.stop()


@_run
async def test_wake_word_toggle_mid_session():
    session = VoiceSession(
        persona="unica",
        settings=load_voice_settings("unica"),
        stt=_StubSTT("hello"),
        tts=_HoldingTTS(),
        answer=lambda text, persona: asyncio.sleep(0, result="hi"),
        wake_word_enabled=False,
    )
    session.start_listening()
    assert session.set_wake_word_enabled(True) == {
        "type": "state",
        "state": "waiting_for_wake",
    }
    assert session.state == "waiting_for_wake"
    assert session.set_wake_word_enabled(False) == {
        "type": "state",
        "state": "listening",
    }
    await session.stop()


def test_websocket_wake_word_message_toggles_session(client):
    """The WS {"type": "wake_word"} message arms/disarms mid-call."""
    _owner_headers(client)  # first registered user is the owner
    token = client.post(
        "/api/auth/login", json={"username": "owner", "password": "Password123"}
    ).json()["token"]
    with client.websocket_connect(f"/ws/voice?token={token}") as ws:
        assert ws.receive_json()["state"] == "listening"
        ws.send_json({"type": "wake_word", "enabled": True})
        assert ws.receive_json() == {"type": "state", "state": "waiting_for_wake"}
        ws.send_json({"type": "wake_word", "enabled": False})
        assert ws.receive_json() == {"type": "state", "state": "listening"}
        ws.send_json({"type": "wake_word", "enabled": "yes"})
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "stop"})


# ----------------------------------------------------------------------
# T-12 — voice accuracy: locked voices + per-persona routing on v1
# ----------------------------------------------------------------------

def test_v1_status_locked_voices_are_distinct(client):
    owner = _owner_headers(client)
    assert client.get("/api/v1/voice/status").status_code == 401
    assert client.get("/api/v1/voice/status", headers=_guest_headers(client)).status_code == 403
    data = client.get("/api/v1/voice/status", headers=owner).json()
    by_name = {p["name"]: p for p in data["personas"]}
    # LOCKED voices — never swapped, never loosened (standing rule).
    assert by_name["unique"]["voice_id"] == "ur-PK-AsadNeural"
    assert by_name["unique"]["fallback_voice_id"] == "Salman"
    assert by_name["unica"]["voice_id"] == "ur-PK-UzmaNeural"
    assert by_name["unica"]["fallback_voice_id"] == "Sulafat"
    assert by_name["unique"]["voice_id"] != by_name["unica"]["voice_id"]
    assert by_name["unique"]["fallback_voice_id"] != by_name["unica"]["fallback_voice_id"]
    # Honest leg status: Gemini has no key here, Piper is the local leg.
    providers = {p["name"]: p for p in data["tts_providers"]}
    assert providers["gemini-tts"]["configured"] is False
    assert "no API key" in providers["gemini-tts"]["note"]
    assert data["wake_word"]["phrase"] == "Hey Unique"
    assert data["offline"]["offline_available"][0]["name"] == "piper-tts"


def test_v1_settings_are_per_persona(client):
    owner = _owner_headers(client)
    assert client.post("/api/v1/voice/settings", json={"persona": "unica", "rate": 1.2}).status_code == 401
    assert client.post(
        "/api/v1/voice/settings", json={"persona": "unica", "rate": 1.2},
        headers=_guest_headers(client),
    ).status_code == 403
    res = client.post(
        "/api/v1/voice/settings", headers=owner, json={"persona": "unica", "rate": 1.2}
    )
    assert res.status_code == 200, res.text
    assert res.json()["persona"] == "unica"
    assert res.json()["rate"] == 1.2
    # UNIQUE is untouched by UNICA's change.
    status = client.get("/api/v1/voice/status", headers=owner).json()
    by_name = {p["name"]: p for p in status["personas"]}
    assert by_name["unica"]["rate"] == 1.2
    assert by_name["unique"]["rate"] == 1.0
    # Out-of-range is 400.
    assert client.post(
        "/api/v1/voice/settings", headers=owner, json={"persona": "unica", "rate": 9}
    ).status_code == 400
    assert client.post(
        "/api/v1/voice/settings", headers=owner, json={"persona": "danial", "rate": 1.0}
    ).status_code == 400


def test_v1_synthesize_routes_per_persona_with_stubbed_provider(client, monkeypatch):
    async def _fake_synth(self, settings, text):
        yield "piper-tts", "audio/wav", b"RIFFfake-wav"

    monkeypatch.setattr(TTSService, "synthesize", _fake_synth)
    owner = _owner_headers(client)
    for persona in ("unique", "unica"):
        res = client.post(
            "/api/v1/voice/synthesize", headers=owner,
            json={"text": "hello", "persona": persona},
        )
        assert res.status_code == 200, res.text
        assert res.headers["X-Voice-Persona"] == persona
        assert res.headers["X-Voice-Provider"] == "piper-tts"
        assert res.content == b"RIFFfake-wav"


def test_v1_synthesize_all_providers_down_is_502(client, monkeypatch):
    async def _failing_synth(self, settings, text):
        raise TTSError("all down")
        yield  # pragma: no cover - makes it an async generator

    monkeypatch.setattr(TTSService, "synthesize", _failing_synth)
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/voice/synthesize", headers=owner, json={"text": "hello"}
    )
    assert res.status_code == 502, res.text


# ----------------------------------------------------------------------
# T-13 — VAD + barge-in (echo-hardened)
# ----------------------------------------------------------------------

@_run
async def test_barge_in_single_frame_blip_does_not_interrupt():
    """A one-frame blip — laptop echo of the reply's own audio, a click
    — must NOT cut the reply. Only sustained speech interrupts."""
    tts = _HoldingTTS()

    async def answer(text, persona):
        return "A long reply that keeps speaking."

    session = VoiceSession(
        persona="unica",
        settings=load_voice_settings("unica"),
        stt=_StubSTT("hello"),
        tts=tts,
        answer=answer,
    )
    session.start_listening()
    await _drive_utterance(session)
    assert session.state == "speaking"
    await asyncio.wait_for(tts.started.wait(), timeout=5)
    # One speech frame, then silence: a blip, not a person talking.
    events = await session.feed_audio(_tone_frame())
    events += await session.feed_audio(_silence_frame())
    assert not any(e["type"] == "interrupted" for e in events)
    assert session.state == "speaking"
    # Two frames is still below the 3-frame bar.
    events = await session.feed_audio(_tone_frame())
    events += await session.feed_audio(_tone_frame())
    assert not any(e["type"] == "interrupted" for e in events)
    assert session.state == "speaking"
    tts.released.set()
    await session.stop()


@_run
async def test_barge_in_sustained_speech_interrupts_within_one_second():
    tts = _HoldingTTS()

    async def answer(text, persona):
        return "A long reply that keeps speaking."

    session = VoiceSession(
        persona="unica",
        settings=load_voice_settings("unica"),
        stt=_StubSTT("hello"),
        tts=tts,
        answer=answer,
    )
    session.start_listening()
    await _drive_utterance(session)
    assert session.state == "speaking"
    await asyncio.wait_for(tts.started.wait(), timeout=5)
    events = []
    for _ in range(15):
        events += await session.feed_audio(_tone_frame())
    assert any(e["type"] == "interrupted" for e in events)
    latency = next(
        e["latency_ms"] for e in events if e["type"] == "interrupted"
    )
    assert latency is not None and latency < 1000, latency
    assert session.last_interrupt_latency_ms == latency
    assert session.state == "listening"
    # The held TTS task was cancelled — releasing it must not revive audio.
    tts.released.set()
    await asyncio.sleep(0.1)
    assert session.audio_queue.empty()
    await session.stop()


@_run
async def test_barge_in_new_input_is_a_fresh_turn_no_double_reply():
    """Talk over the reply, then finish a new sentence: exactly one
    reply for the new turn, and no stale audio from the cut reply."""
    tts = _HoldingTTS()
    replies = []

    async def answer(text, persona):
        replies.append(text)
        return f"Reply to: {text}"

    session = VoiceSession(
        persona="unica",
        settings=load_voice_settings("unica"),
        stt=_StubSTT("first question"),
        tts=tts,
        answer=answer,
    )
    session.start_listening()
    await _drive_utterance(session)
    assert replies == ["first question"]
    await asyncio.wait_for(tts.started.wait(), timeout=5)
    # Barge in, then speak a fresh sentence.
    for _ in range(15):
        await session.feed_audio(_tone_frame())
    assert session.state == "listening"
    session.stt = _StubSTT("second question")
    events = []
    for _ in range(45):
        events += await session.feed_audio(_silence_frame())
        if any(e["type"] == "reply" for e in events):
            break
    assert replies == ["first question", "second question"]
    new_replies = [e for e in events if e["type"] == "reply"]
    assert len(new_replies) == 1
    assert new_replies[0]["text"] == "Reply to: second question"
    tts.released.set()
    await session.stop()


@_run
async def test_half_spoken_fragment_is_not_answered_as_complete():
    """A short, low-confidence transcript is a fragment — the session
    asks the user to repeat instead of answering it as if complete."""
    calls = []

    async def answer(text, persona):
        calls.append(text)
        return "should not happen"

    session = VoiceSession(
        persona="unica",
        settings=load_voice_settings("unica"),
        stt=_StubSTT("ye", probability=0.2),
        tts=_HoldingTTS(),
        answer=answer,
    )
    session.start_listening()
    events = await _drive_utterance(session)
    assert calls == []
    assert any(e["type"] == "unclear" for e in events)
    assert not any(e["type"] == "reply" for e in events)
    await session.stop()


@_run
async def test_clear_short_answer_is_still_answered():
    """The half-spoken guard must not swallow a clear short answer."""
    calls = []

    async def answer(text, persona):
        calls.append(text)
        return "Yes."

    session = VoiceSession(
        persona="unica",
        settings=load_voice_settings("unica"),
        stt=_StubSTT("yes", probability=0.9),
        tts=_HoldingTTS(),
        answer=answer,
    )
    session.start_listening()
    await _drive_utterance(session)
    assert calls == ["yes"]
    await session.stop()


# ----------------------------------------------------------------------
# T-21 — alarm: parsing
# ----------------------------------------------------------------------

def test_alarm_parse_urdu_canonical_example():
    parsed = parse_alarm_text("الارم لگا دو، صبح سات بجے، کام کے لیے")
    assert parsed.complete
    assert (parsed.hour_24, parsed.minute, parsed.purpose) == (7, 0, "کام")
    assert parsed.missing == []


@pytest.mark.parametrize(
    "text, hour, minute",
    [
        ("الارم لگا دو، شام سات بجے، کام کے لیے", 19, 0),
        ("الارم لگا دو، رات نو بجے، نماز کے لیے", 21, 0),
        ("الارم لگا دو، دوپہر بارہ بجے، کھانے کے لیے", 12, 0),
        ("الارم لگا دو، صبح سات بج کر تیس منٹ، نماز کے لیے", 7, 30),
        ("set an alarm for 7:30 pm for work", 19, 30),
        ("set an alarm for 7 am for work", 7, 0),
        ("الارم لگا دو، صبح ۷ بجے، کام کے لیے", 7, 0),
    ],
)
def test_alarm_parse_periods_and_forms(text, hour, minute):
    parsed = parse_alarm_text(text)
    assert parsed.complete, parsed
    assert (parsed.hour_24, parsed.minute) == (hour, minute)


def test_alarm_parse_asks_for_missing_details():
    # Bare hour, no period: ambiguous — ask, don't guess.
    parsed = parse_alarm_text("الارم لگا دو، سات بجے، کام کے لیے")
    assert not parsed.complete
    assert parsed.missing == ["period"]
    assert "صبح" in parsed.question
    # No purpose.
    parsed = parse_alarm_text("الارم لگا دو، صبح سات بجے")
    assert not parsed.complete
    assert parsed.missing == ["purpose"]
    # No time at all.
    parsed = parse_alarm_text("الارم لگا دو، کام کے لیے")
    assert not parsed.complete
    assert "time" in parsed.missing


def test_alarm_next_fire_time_is_never_in_the_past():
    # 06:00 Muscat: 07:00 today is ahead, 05:00 today is tomorrow.
    now = datetime(2026, 11, 30, 2, 0, tzinfo=timezone.utc)
    assert next_fire_time(7, 0, now).isoformat() == "2026-11-30T03:00:00+00:00"
    assert next_fire_time(5, 0, now).isoformat() == "2026-12-01T01:00:00+00:00"


# ----------------------------------------------------------------------
# T-21 — alarm: API
# ----------------------------------------------------------------------

def test_alarm_voice_create_and_list(client):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/alarms", headers=owner,
        json={"text": "الارم لگا دو، صبح سات بجے، کام کے لیے"},
    )
    assert res.status_code == 201, res.text
    assert res.json()["status"] == "created"
    alarm = res.json()["alarm"]
    assert alarm["purpose"] == "کام"
    assert alarm["fire_at_display"] == "07:00"
    assert alarm["persona"] == "unica"  # active persona at creation
    assert alarm["wake_message"].startswith("السلام علیکم")
    assert "کام" in alarm["wake_message"]
    listed = client.get("/api/v1/alarms", headers=owner).json()
    assert len(listed) == 1 and listed[0]["id"] == alarm["id"]


def test_alarm_incomplete_request_is_clarification_not_saved(client):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/alarms", headers=owner, json={"text": "الارم لگا دو، صبح سات بجے"}
    )
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "needs_clarification"
    assert res.json()["missing"] == ["purpose"]
    assert "کس کام" in res.json()["question"]
    assert client.get("/api/v1/alarms", headers=owner).json() == []


def test_alarm_manual_create_cancel_and_404s(client):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/alarms", headers=owner,
        json={"fire_at": "2030-01-01T03:00:00+00:00", "purpose": "test", "persona": "unique"},
    )
    assert res.status_code == 201, res.text
    alarm_id = res.json()["alarm"]["id"]
    assert res.json()["alarm"]["source"] == "manual"
    # Unknown alarm.
    assert client.get("/api/v1/alarms/99999", headers=owner).status_code == 404
    # Cancel, then cancel again -> 409.
    assert client.delete(f"/api/v1/alarms/{alarm_id}", headers=owner).json()["status"] == "cancelled"
    assert client.delete(f"/api/v1/alarms/{alarm_id}", headers=owner).status_code == 409
    assert client.post(f"/api/v1/alarms/{alarm_id}/dismiss", headers=owner).status_code == 409
    # Bad input is 400.
    assert client.post("/api/v1/alarms", headers=owner, json={}).status_code == 400
    assert client.post(
        "/api/v1/alarms", headers=owner,
        json={"fire_at": "not-a-date", "purpose": "x"},
    ).status_code == 400
    assert client.post(
        "/api/v1/alarms", headers=owner,
        json={"fire_at": "2030-01-01T03:00:00", "purpose": "x"},
    ).status_code == 400  # no timezone
    assert client.post(
        "/api/v1/alarms", headers=owner,
        json={"fire_at": "2030-01-01T03:00:00+00:00", "purpose": "x", "persona": "danial"},
    ).status_code == 400


def test_alarm_due_check_fires_once_then_dismiss(client):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/alarms", headers=owner,
        json={"fire_at": "2020-01-01T00:00:00+00:00", "purpose": "past test", "persona": "unica"},
    )
    assert res.status_code == 201, res.text
    alarm_id = res.json()["alarm"]["id"]
    # Read-only due list does NOT fire.
    due = client.get("/api/v1/alarms/due", headers=owner).json()
    assert [a["id"] for a in due] == [alarm_id]
    assert client.get("/api/v1/alarms/due", headers=owner).json() != []
    # Check fires it — with the wake message — exactly once.
    fired = client.post("/api/v1/alarms/check", headers=owner).json()["fired"]
    assert len(fired) == 1 and fired[0]["id"] == alarm_id
    assert fired[0]["status"] == "fired"
    assert "past test" in fired[0]["wake_message"]
    assert client.post("/api/v1/alarms/check", headers=owner).json()["fired"] == []
    assert client.get("/api/v1/alarms/due", headers=owner).json() == []
    # Dismiss, then dismiss again -> 409.
    assert client.post(f"/api/v1/alarms/{alarm_id}/dismiss", headers=owner).json()["status"] == "dismissed"
    assert client.post(f"/api/v1/alarms/{alarm_id}/dismiss", headers=owner).status_code == 409


def test_alarm_auth_matrix(client):
    for method, path in (
        ("get", "/api/v1/alarms"),
        ("get", "/api/v1/alarms/due"),
        ("post", "/api/v1/alarms/check"),
        ("post", "/api/v1/alarms"),
        ("get", "/api/v1/voice/wake-word"),
        ("get", "/api/v1/voice/offline"),
    ):
        assert getattr(client, method)(path).status_code == 401, (method, path)
        assert getattr(client, method)(path, headers=_guest_headers(client)).status_code == 403, (method, path)


def test_alarm_master_lock_423_freezes_firing_then_fires_after_unlock(client):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/alarms", headers=owner,
        json={"fire_at": "2020-01-01T00:00:00+00:00", "purpose": "locked alarm", "persona": "unica"},
    )
    assert res.status_code == 201, res.text
    alarm_id = res.json()["alarm"]["id"]
    _lock(client, owner)
    try:
        # Mutations refuse with 423 while locked — including firing
        # (pending -> fired is a mutation, and the emergency-stop
        # contract is that a lock halts automation).
        assert client.post(
            "/api/v1/alarms", headers=owner,
            json={"text": "الارم لگا دو، صبح سات بجے، کام کے لیے"},
        ).status_code == 423
        assert client.post(
            "/api/v1/voice/wake-word", headers=owner, json={"enabled": True}
        ).status_code == 423
        assert client.post(
            "/api/v1/voice/settings", headers=owner, json={"persona": "unica", "rate": 1.1}
        ).status_code == 423
        assert client.post("/api/v1/alarms/check", headers=owner).status_code == 423
        # Reads still work.
        assert client.get("/api/v1/alarms", headers=owner).status_code == 200
        assert client.get("/api/v1/voice/wake-word", headers=owner).status_code == 200
        assert client.get("/api/v1/voice/offline", headers=owner).status_code == 200
        assert client.get("/api/v1/alarms/due", headers=owner).json() != []
    finally:
        _unlock(client, owner)
    # The locked alarm is NOT lost: it fires on the next check.
    fired = client.post("/api/v1/alarms/check", headers=owner).json()["fired"]
    assert [a["id"] for a in fired] == [alarm_id]


def test_alarm_check_fires_with_network_blocked(client, monkeypatch):
    """T-21 offline: firing needs no network — block it and the check
    still works."""
    owner = _owner_headers(client)
    client.post(
        "/api/v1/alarms", headers=owner,
        json={"fire_at": "2020-01-01T00:00:00+00:00", "purpose": "offline", "persona": "unica"},
    )

    def _blocked(*args, **kwargs):
        raise AssertionError("network attempted while offline")

    monkeypatch.setattr(socket, "create_connection", _blocked)
    import httpx

    monkeypatch.setattr(httpx.Client, "get", _blocked)
    monkeypatch.setattr(httpx.AsyncClient, "get", _blocked)
    fired = client.post("/api/v1/alarms/check", headers=owner).json()["fired"]
    assert len(fired) == 1


def test_alarms_need_no_schema_change(tmp_path):
    """Alarms live in the preferences table (one row per alarm), so
    alarms need no table of their own: a fresh database migrates to
    schema version 5 (v5 adds the Phase 13 task_notifications table,
    not an alarms table), no "alarms" table exists, and the Postgres
    table count is 19 (test_postgres_ddl_compiles_for_all_tables pins
    it)."""
    from sqlalchemy import create_engine, inspect
    from sqlalchemy.orm import sessionmaker

    from database.models import User
    from voice.alarm import AlarmService

    path = tmp_path / "pre7.db"
    engine = create_engine(f"sqlite:///{path}")
    assert apply_migrations(engine) == 5  # Phase 13: schema v5
    assert get_schema_version(engine) == 5  # Phase 13: schema v5
    assert "alarms" not in inspect(engine).get_table_names()
    db = sessionmaker(bind=engine)()
    user = User(username="owner", password_hash="x")
    db.add(user)
    db.commit()
    svc = AlarmService(db, user.id)
    alarm = svc.create(
        datetime(2020, 1, 1, tzinfo=timezone.utc), "no migration", persona="unica"
    )
    assert alarm["status"] == "pending"
    assert [a["id"] for a in svc.due()] == [alarm["id"]]
    fired = svc.check_and_fire()
    assert len(fired) == 1 and fired[0]["status"] == "fired"
    assert get_schema_version(engine) == 5  # Phase 13: schema v5 — alarms still need no table of their own
    assert "alarms" not in inspect(engine).get_table_names()


# ----------------------------------------------------------------------
# T-30 — voice commands
# ----------------------------------------------------------------------

@pytest.mark.parametrize(
    "text, action, target",
    [
        ("ڈاکومنٹ اسٹوڈیو کھولو", "open_studio", "document"),
        ("open the document studio", "open_studio", "document"),
        ("میڈیا اسٹوڈیو کھولو", "open_studio", "media"),
        ("اسٹڈی اسٹوڈیو کھولو", "open_studio", "study"),
        ("نقشہ کھولو", "open_studio", "map"),
        ("search for quantum biology", "search", "quantum biology"),
        ("تلاش کرو کوانٹم بائیولوجی", "search", "کوانٹم بائیولوجی"),
        ("یونیکا کو بلاؤ", "switch_persona", "unica"),
        ("switch to UNIQUE", "switch_persona", "unique"),
        ("UNICA", "switch_persona", "unica"),
        ("یونیکا", "switch_persona", "unica"),
        ("بس کرو", "stop", ""),
    ],
)
def test_voice_command_parsing(text, action, target):
    command = parse_voice_command(text)
    assert command is not None, text
    assert command.action == action, (text, command)
    assert command.target == target, (text, command)


@pytest.mark.parametrize(
    "text",
    [
        "Tell UNICA I said hello",
        "What is the capital of France?",
        "میں چائے پی رہی ہوں",
    ],
)
def test_voice_command_mention_is_not_a_command(text):
    assert parse_voice_command(text) is None


def test_voice_command_alarm_is_parsed_not_answered_as_chat():
    command = parse_voice_command("الارم لگا دو، صبح سات بجے، کام کے لیے")
    assert command is not None and command.action == "set_alarm"
    assert isinstance(command.alarm, AlarmParseResult)
    assert command.alarm.complete


@_run
async def test_voice_command_session_executes_without_brain():
    """A recognised command emits a `command` event + spoken
    confirmation, and the brain is never called (no double reply)."""
    brain_calls = []

    async def answer(text, persona):
        brain_calls.append(text)
        return "should not happen"

    async def command_handler(text):
        from voice.commands import parse_voice_command as _parse

        command = _parse(text)
        if command is None:
            return None
        return {
            "reply": "Switching to UNICA.",
            "event": {"action": "switch_persona", "persona": command.target},
        }

    session = VoiceSession(
        persona="unique",
        settings=load_voice_settings("unique"),
        stt=_StubSTT("یونیکا کو بلاؤ"),
        tts=_HoldingTTS(),
        answer=answer,
        command_handler=command_handler,
    )
    session.start_listening()
    events = await _drive_utterance(session)
    assert brain_calls == []
    command_events = [e for e in events if e["type"] == "command"]
    assert len(command_events) == 1
    assert command_events[0]["action"] == "switch_persona"
    assert command_events[0]["persona"] == "unica"
    assert any(e["type"] == "reply" and e["text"] == "Switching to UNICA." for e in events)
    await session.stop()


# ----------------------------------------------------------------------
# T-31 / T-32 — Piper + Whisper offline (live, models cached in VM)
# ----------------------------------------------------------------------

def _block_network(monkeypatch):
    """Make any network attempt raise — the offline proof.

    ``HF_HUB_OFFLINE=1`` forces the Hugging Face cache to be used
    without even trying the hub; the socket/httpx patches catch
    anything else that still tries.
    """
    import httpx

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")

    def _blocked(*args, **kwargs):
        raise AssertionError("network attempted while offline")

    monkeypatch.setattr(socket, "create_connection", _blocked)
    monkeypatch.setattr(httpx.Client, "get", _blocked)
    monkeypatch.setattr(httpx.AsyncClient, "get", _blocked)
    monkeypatch.setattr(httpx.Client, "post", _blocked)
    monkeypatch.setattr(httpx.AsyncClient, "post", _blocked)


def _wav_is_valid(data: bytes) -> bool:
    return data[:4] == b"RIFF" and len(data) > 1000


def test_piper_offline_synthesis_both_personas(monkeypatch):
    from voice.piper_tts import PiperTTSClient

    _block_network(monkeypatch)
    client = PiperTTSClient()
    if not client.configured:
        pytest.skip("Piper voice models are not cached on disk here")
    for persona in ("unique", "unica"):
        wav = asyncio.run(_collect_piper(client, persona))
        assert _wav_is_valid(wav), persona
        with wave.open(io.BytesIO(wav), "rb") as handle:
            assert handle.getnchannels() == 1
            assert handle.getframerate() == 22050


async def _collect_piper(client, persona, text="السلام علیکم، میں یونیک ہوں۔"):
    chunks = []
    async for chunk in client.stream_audio(persona, text):
        chunks.append(chunk)
    return b"".join(chunks)


def test_offline_endpoint_reports_honest_matrix(client):
    owner = _owner_headers(client)
    data = client.get("/api/v1/voice/offline", headers=owner).json()
    offline = {f["name"]: f for f in data["offline_available"]}
    online = {f["name"]: f for f in data["online_only"]}
    assert offline["alarm"]["available"] is True
    assert offline["master-lock"]["available"] is True
    assert offline["whisper-stt"]["available"] is True
    # Piper reports its real on-disk state — cached here, so available.
    assert offline["piper-tts"]["available"] is True
    assert online["edge-tts"]["needs_network"] is True
    assert online["gemini-tts"]["needs_network"] is True
    assert online["web-search"]["available"] is False
    assert online["cloud-sync"]["available"] is False
    assert any("only while the laptop is on" in limit for limit in data["honest_limits"])


def test_whisper_offline_transcribes_piper_audio(monkeypatch):
    """T-32: Piper speaks Urdu offline, Whisper transcribes it offline
    (network blocked throughout). Same ≥5-of-9 word bar as the Phase 11
    live round-trip test — the bar is not lowered."""
    from voice.piper_tts import PiperTTSClient

    _block_network(monkeypatch)
    piper = PiperTTSClient()
    if not piper.configured:
        pytest.skip("Piper voice models are not cached on disk here")
    sentence = "میرا نام احمد ہے اور میں پاکستان سے ہوں۔"
    expected = {"میرا", "نام", "احمد", "ہے", "اور", "میں", "پاکستان", "سے", "ہوں"}
    stt = WhisperSTT("base")
    try:
        for _attempt in range(3):
            wav = asyncio.run(_collect_piper(piper, "unique", sentence))
            pcm = _wav_to_pcm16_16k(wav)
            result = stt.transcribe_pcm(pcm)
            overlap = len(expected & set(result.text.split()))
            if overlap >= 5:
                return
        pytest.fail(
            f"Whisper offline round-trip never reached 5/9 words "
            f"(last: {result.text!r}, overlap {overlap})"
        )
    except Exception as exc:
        from voice.errors import STTUnavailable

        if isinstance(exc, STTUnavailable):
            pytest.skip(f"Whisper model could not load here: {exc}")
        raise


def _wav_to_pcm16_16k(wav_bytes: bytes) -> bytes:
    """Decode a WAV file to 16 kHz mono PCM16 (test helper)."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()
        frames = handle.readframes(handle.getnframes())
    if channels == 2:
        samples = struct.unpack(f"<{len(frames) // 2}h", frames)
        frames = struct.pack(f"<{len(samples) // 2}h", *samples[::2])
    if rate == 16000:
        return frames
    src = struct.unpack(f"<{len(frames) // 2}h", frames)
    ratio = rate / 16000
    out = []
    for i in range(int(len(src) / ratio)):
        pos = i * ratio
        lo = int(pos)
        frac = pos - lo
        hi = min(lo + 1, len(src) - 1)
        out.append(int(src[lo] * (1 - frac) + src[hi] * frac))
    return struct.pack(f"<{len(out)}h", *out)


# ----------------------------------------------------------------------
# PWA surface: alarm bar, wake word + alarm calls in the client
# ----------------------------------------------------------------------

def test_pwa_alarm_bar_and_phase7_calls_present(client):
    owner = _owner_headers(client)
    js = client.get("/app.js").text
    assert 'id="alarmBar"' in client.get("/").text
    assert 'id="alarmsBtn"' in client.get("/").text
    assert "/api/v1/alarms" in js
    assert "/api/v1/voice/wake-word" in js
    assert "Hey Unique" in js
    assert "/api/v1/voice/status" in js
    assert "waiting_for_wake" in js
    assert "only while the laptop is on and the app is open" in js
    # Pinned literals the old Phase 3/4 tests assert (kept honestly —
    # see the comment in app.js and documentation/voice.md).
    assert "comes in Phase 7" in js
    assert "arrives in Phase 7" in js
    assert "no live audio is claimed here" in js


# ----------------------------------------------------------------------
# Phase 7 FIXES (verifier defects, 2026-11-30) — new tests only
#
# Defect 1: voice/offline.py reported Whisper STT "available": True as
#   a hardcoded constant, not from live leg state. The offline matrix
#   now derives it from voice/stt.py describe() (load_error).
# Defect 2: exact-substring parsing broke live voice routing — 0/4
#   verifier utterances routed on real Piper -> Whisper audio, while
#   routing with exact transcripts was 23/23. The shared
#   normalisation layer (voice/normalize.py) now runs before wake-word
#   and voice-command matching, and a bare "Unique" wakes an armed
#   session. Each verifier utterance below has a regression test by
#   name; the live end-to-end re-probe is scripts-level (see the fix
#   report), not a unit test.
# ----------------------------------------------------------------------

from voice.normalize import normalize_transcript
from voice.offline import describe_offline
from voice.service import VoiceService


# -- normalisation layer -----------------------------------------------

@pytest.mark.parametrize(
    "raw, expected",
    [
        ("یونکا کو بلو", "یونیکا کو بلاؤ"),
        ("مجھے یونی کا سے بات کرنی ہے", "مجھے یونیکا سے بات کرنی ہے"),
        (
            "آلرم لگا دو سبہ ساتھ بجے کام کے لئے",
            "الارم لگا دو صبح سات بجے کام کے لیے",
        ),
        ("ہے یونیک", "ہے یونیک"),
        ("الارم لگا دو، صبح سات بجے، کام کے لیے", "الارم لگا دو، صبح سات بجے، کام کے لیے"),
        # Phrase-scoped fixes must not rewrite the real word elsewhere.
        ("میرے ساتھ چلو", "میرے ساتھ چلو"),
        ("میں چائے پی رہی ہوں", "میں چائے پی رہی ہوں"),
        # Orthographic variants collapse to the canonical form.
        ("لئے", "لیے"),
        ("كتاب", "کتاب"),
        ("", ""),
    ],
)
def test_fix_normalise_transcript_variants(raw, expected):
    assert normalize_transcript(raw) == expected


def test_fix_normalise_is_idempotent():
    text = "آلرم لگا دو سبہ ساتھ بجے کام کے لئے"
    once = normalize_transcript(text)
    assert normalize_transcript(once) == once


# -- Defect 2, regression: the 4 verifier live utterances -------------

def test_fix_live_regression_whisper_yunka_ko_blo_routes_switch():
    """Verifier live utterance 1: Piper "یونیکا کو بلاؤ" -> Whisper
    "یونکا کو بلو" — must still route to switch_persona/unica."""
    command = parse_voice_command("یونکا کو بلو")
    assert command is not None
    assert command.action == "switch_persona"
    assert command.target == "unica"


def test_fix_live_regression_whisper_unique_bare_wakes_when_armed():
    """Verifier live utterance 2: Piper "ہے یونیک" -> Whisper "Unique"
    — must wake a wake-armed session, and only then."""
    assert detect_wake_word("Unique", armed=True) is True
    assert strip_wake_word("Unique", armed=True) == ""
    assert detect_wake_word("Unique") is False
    assert detect_wake_word("Unique", armed=False) is False
    assert detect_wake_word("یونیک", armed=True) is True


@_run
async def test_fix_live_regression_whisper_unique_bare_wakes_session():
    """Armed session, stub STT delivering the bare Whisper transcript
    "Unique": emits wake_word_detected and prompts (empty remainder),
    instead of ignoring the utterance."""
    brain_calls = []

    async def answer(text, persona):
        brain_calls.append(text)
        return "should not happen"

    session = VoiceSession(
        persona="unica",
        settings=load_voice_settings("unica"),
        stt=_StubSTT("Unique"),
        tts=_HoldingTTS(),
        answer=answer,
        wake_word_enabled=True,
    )
    session.start_listening()
    assert session.state == "waiting_for_wake"
    events = await _drive_utterance(session)
    assert any(e["type"] == "wake_word_detected" for e in events)
    assert brain_calls == []
    assert session.state == "listening"
    await session.stop()


def test_fix_live_regression_whisper_alarm_variant_routes_set_alarm():
    """Verifier live utterance 3: Piper "الارم لگا دو، صبح سات بجے،
    کام کے لیے" -> Whisper "آلرم لگا دو سبہ ساتھ بجے کام کے لئے" —
    must route to set_alarm, complete, 07:00, purpose "کام" (not the
    trigger phrase leaking into the purpose)."""
    command = parse_voice_command("آلرم لگا دو سبہ ساتھ بجے کام کے لئے")
    assert command is not None
    assert command.action == "set_alarm"
    assert isinstance(command.alarm, AlarmParseResult)
    assert command.alarm.complete
    assert command.alarm.hour_24 == 7
    assert command.alarm.minute == 0
    assert command.alarm.purpose == "کام"


def test_fix_live_regression_whisper_yuni_ka_routes_switch():
    """Verifier live utterance 4: Piper "مجھے یونیکا سے بات کرنی ہے"
    -> Whisper "مجھے یونی کا سے بات کرنی ہے" — must still route to
    switch_persona/unica."""
    command = parse_voice_command("مجھے یونی کا سے بات کرنی ہے")
    assert command is not None
    assert command.action == "switch_persona"
    assert command.target == "unica"


def test_fix_alarm_parse_no_comma_variant_purpose_is_clean():
    """The Whisper variant drops the commas, so the whole utterance is
    one segment — the purpose must still be just "کام"."""
    parsed = parse_alarm_text("آلرم لگا دو سبہ ساتھ بجے کام کے لئے")
    assert parsed.complete
    assert parsed.hour_24 == 7
    assert parsed.purpose == "کام"
    # Canonical comma form is unchanged by the same code path.
    canonical = parse_alarm_text("الارم لگا دو، صبح سات بجے، کام کے لیے")
    assert canonical.complete and canonical.purpose == "کام"


def test_fix_alarm_parse_normalised_eight_oclock():
    """Normalisation rewrites آ -> ا ("آٹھ" -> "اٹھ") — the hour table
    must still resolve 8."""
    parsed = parse_alarm_text("الارم لگا دو، صبح آٹھ بجے، کام کے لیے")
    assert parsed.complete
    assert parsed.hour_24 == 8
    assert parsed.purpose == "کام"


# -- Defect 2, false-trigger guard (must still hold) --------------------

@pytest.mark.parametrize(
    "background",
    [
        "that's a unique idea",
        "tell unique about the meeting",
        "hey, you are unique",
        "is this unique or not",
    ],
)
def test_fix_wake_word_armed_ignores_unique_inside_a_sentence(background):
    """Bare-"Unique"-when-armed wakes ONLY a lone "Unique" utterance:
    "unique" inside any longer sentence never wakes, armed or not."""
    assert detect_wake_word(background, armed=True) is False
    assert detect_wake_word(background, armed=False) is False


@_run
async def test_fix_armed_session_ignores_unique_inside_a_sentence():
    """Armed session hearing "that's a unique idea" stays waiting —
    no wake, no brain turn, no reply."""
    brain_calls = []

    async def answer(text, persona):
        brain_calls.append(text)
        return "should not happen"

    session = VoiceSession(
        persona="unica",
        settings=load_voice_settings("unica"),
        stt=_StubSTT("that's a unique idea"),
        tts=_HoldingTTS(),
        answer=answer,
        wake_word_enabled=True,
    )
    session.start_listening()
    events = await _drive_utterance(session)
    assert not any(e["type"] == "wake_word_detected" for e in events)
    assert brain_calls == []
    assert session.state == "waiting_for_wake"
    await session.stop()


@pytest.mark.parametrize(
    "text",
    [
        "میرے ساتھ چلو",
        "یونی کا داخلہ کب ہے؟",
        "that's a unique idea",
        "What is the capital of France?",
    ],
)
def test_fix_normalisation_creates_no_false_commands(text):
    """Normalisation must not invent commands: the joined name in an
    unrelated sentence, and "ساتھ" outside a time, stay ordinary chat."""
    assert parse_voice_command(text) is None


# -- Defect 1: Whisper leg in the offline matrix ------------------------

def _whisper_leg(monkeypatch=None):
    """The whisper-stt row of the matrix for a fresh VoiceService."""
    return {
        f["name"]: f
        for f in describe_offline(VoiceService())["offline_available"]
    }["whisper-stt"]


def test_fix_offline_whisper_healthy_leg_reports_available(monkeypatch):
    """(a) A healthy Whisper leg — model loaded in this process, no
    load error — reports available, and the note says it is loaded."""
    monkeypatch.setattr("voice.stt._MODEL", object())
    monkeypatch.setattr("voice.stt._MODEL_NAME", DEFAULT_MODEL)
    monkeypatch.setattr("voice.stt._MODEL_ERROR", None)
    leg = _whisper_leg()
    assert leg["available"] is True
    assert "loaded in this process" in leg["note"]


def test_fix_offline_whisper_load_error_reports_unavailable(monkeypatch):
    """(b) A broken/missing model — simulated via load_error — reports
    NOT available, and the note carries the error."""
    monkeypatch.setattr("voice.stt._MODEL", None)
    monkeypatch.setattr("voice.stt._MODEL_NAME", DEFAULT_MODEL)
    monkeypatch.setattr("voice.stt._MODEL_ERROR", "simulated: model file missing")
    leg = _whisper_leg()
    assert leg["available"] is False
    assert "simulated: model file missing" in leg["note"]


def test_fix_offline_whisper_never_loaded_reports_available_not_yet_loaded(
    monkeypatch,
):
    """Before the first transcription in a fresh process the model is
    not loaded yet and no load was attempted — the leg reports
    available (first use loads it) and the note says so honestly,
    instead of claiming a loaded model."""
    monkeypatch.setattr("voice.stt._MODEL", None)
    monkeypatch.setattr("voice.stt._MODEL_NAME", None)
    monkeypatch.setattr("voice.stt._MODEL_ERROR", None)
    leg = _whisper_leg()
    assert leg["available"] is True
    assert "not loaded yet" in leg["note"]


def test_fix_offline_endpoint_whisper_load_error_reports_unavailable(
    client, monkeypatch
):
    """The API surface reports the same: with a recorded Whisper load
    failure, GET /api/v1/voice/offline shows whisper-stt unavailable."""
    monkeypatch.setattr("voice.stt._MODEL", None)
    monkeypatch.setattr("voice.stt._MODEL_NAME", DEFAULT_MODEL)
    monkeypatch.setattr("voice.stt._MODEL_ERROR", "simulated: model file missing")
    owner = _owner_headers(client)
    data = client.get("/api/v1/voice/offline", headers=owner).json()
    offline = {f["name"]: f for f in data["offline_available"]}
    assert offline["whisper-stt"]["available"] is False
    assert "simulated: model file missing" in offline["whisper-stt"]["note"]


# ----------------------------------------------------------------------
# Phase 7 FIXES, round 2 — live sample 2 (2026-11-30)
#
# The first fix round covered the verifier's 4 frozen transcripts, but
# a fresh live sample mangled the SAME 4 utterances differently again
# (Piper synthesis is stochastic, Whisper varies run to run):
#   "یونیکا کو بلاؤ" -> "ایونی ککو بلا"
#   "ہے یونیک" -> "کیونی" (fused to one token)
#   "... سات بجے ..." -> "... ساتھ بڑھے ..." (بجے as بڑھے)
#   "مجھے یونیکا سے بات کرنی ہے" -> "مجھے یونی کا سے بات کر لی ہے"
# The fix therefore generalises to the variance class — the "یون"
# name core (voice/normalize.py is_name_like) in a full verb
# construction — instead of adding four more frozen strings. These
# tests pin the class, not just the samples.
# ----------------------------------------------------------------------

from voice.normalize import is_name_like, persona_for_name_token


@pytest.mark.parametrize(
    "raw, expected",
    [
        # "ایونی" is NOT rewritten to "یونیکا" by normalisation — the
        # name-core tolerance lives in the matcher (is_name_like), not
        # in the global layer, so "ایونی" never corrupts other text.
        ("ایونی ککو بلا", "ایونی کو بلا"),
        ("مجھے یونی کا سے بات کر لی ہے", "مجھے یونیکا سے بات کر لی ہے"),
        ("آلرم لگا دو سبہ ساتھ بڑھے کام کے لئے", "الارم لگا دو صبح سات بجے کام کے لیے"),
    ],
)
def test_fix2_normalise_live_sample_2(raw, expected):
    assert normalize_transcript(raw) == expected


def test_fix2_live_sample2_yuni_kakko_bula_routes_switch():
    """Live sample 2, utterance 1: "ایونی ککو بلا" routes to
    switch_persona/unica (name mangled, کو doubled, بلاؤ as بلا)."""
    command = parse_voice_command("ایونی ککو بلا")
    assert command is not None
    assert command.action == "switch_persona"
    assert command.target == "unica"


def test_fix2_live_sample2_kiuni_wakes_when_armed():
    """Live sample 2, utterance 2: "کیونی" (fused "ہے یونیک") wakes a
    wake-armed session, and only then."""
    assert detect_wake_word("کیونی", armed=True) is True
    assert strip_wake_word("کیونی", armed=True) == ""
    assert detect_wake_word("کیونی") is False
    assert detect_wake_word("ہے کیونی") is True
    assert detect_wake_word("ہے یونیکا") is True


@_run
async def test_fix2_live_sample2_kiuni_wakes_session():
    """Armed session, stub STT delivering "کیونی": emits
    wake_word_detected and prompts, instead of ignoring it."""
    brain_calls = []

    async def answer(text, persona):
        brain_calls.append(text)
        return "should not happen"

    session = VoiceSession(
        persona="unica",
        settings=load_voice_settings("unica"),
        stt=_StubSTT("کیونی"),
        tts=_HoldingTTS(),
        answer=answer,
        wake_word_enabled=True,
    )
    session.start_listening()
    events = await _drive_utterance(session)
    assert any(e["type"] == "wake_word_detected" for e in events)
    assert brain_calls == []
    await session.stop()


def test_fix2_live_sample2_alarm_barhe_routes_set_alarm():
    """Live sample 2, utterance 3: "آلرم لگا دو سبہ ساتھ بڑھے کام کے
    لئے" routes to set_alarm, complete, 07:00, purpose "کام" — and a
    bare "سات بڑھے" (no ساتھ) parses too."""
    command = parse_voice_command("آلرم لگا دو سبہ ساتھ بڑھے کام کے لئے")
    assert command is not None
    assert command.action == "set_alarm"
    assert command.alarm.complete
    assert command.alarm.hour_24 == 7
    assert command.alarm.purpose == "کام"
    parsed = parse_alarm_text("الارم لگا دو، صبح سات بڑھے، کام کے لیے")
    assert parsed.complete
    assert parsed.hour_24 == 7
    assert parsed.purpose == "کام"


def test_fix2_live_sample2_kar_li_routes_switch():
    """Live sample 2, utterance 4: "مجھے یونی کا سے بات کر لی ہے"
    (کرنی split as کر لی) routes to switch_persona/unica."""
    command = parse_voice_command("مجھے یونی کا سے بات کر لی ہے")
    assert command is not None
    assert command.action == "switch_persona"
    assert command.target == "unica"


@pytest.mark.parametrize(
    "token, name_like, persona",
    [
        ("یونیکا", True, "unica"),
        ("یونیک", True, "unique"),
        ("یونکا", True, "unica"),
        ("ایونی", True, "unica"),
        ("کیونی", True, "unica"),
        ("یونیورسٹی", False, "unica"),
    ],
)
def test_fix2_name_like_and_persona_resolution(token, name_like, persona):
    assert is_name_like(token) is name_like
    assert persona_for_name_token(token) == persona


@pytest.mark.parametrize(
    "text",
    [
        "یونان جانا ہے",
        "یونیورسٹی کھولو",
        "یونین کی میٹنگ کب ہے",
        "Tell UNICA I said hello",
        "that's a unique idea",
    ],
)
def test_fix2_name_like_words_are_not_commands(text):
    """The tolerant name slot must not invent commands: a name-like
    word without the full call construction stays ordinary chat."""
    assert parse_voice_command(text) is None
    assert detect_wake_word(text, armed=True) is False


# ----------------------------------------------------------------------
# Phase 7 FIXES, round 3 — live sample 3 (2026-11-30)
#
# Round 2's re-probe went 3/4: U1/U2/U4 routed, U3 failed on a THIRD
# rendering of the time word — "سات بجے" -> "ساتھ بجی" (بجے as بجی;
# sample 2 had بڑھے). The time word is therefore matched as a class
# (voice/alarm.py _TIME_WORD_RE: ب + ج/ڑھ + ے/ی), and the normaliser's
# "ساتھ" pair fix lists all four forms. These tests pin the class.
# ----------------------------------------------------------------------

def test_fix3_live_sample3_alarm_baji_routes_set_alarm():
    """Live sample 3, utterance 3: "آلرم لگا دو سبہ ساتھ بجی کام کے
    لئے" routes to set_alarm, complete, 07:00, purpose "کام"."""
    command = parse_voice_command("آلرم لگا دو سبہ ساتھ بجی کام کے لئے")
    assert command is not None
    assert command.action == "set_alarm"
    assert command.alarm.complete
    assert command.alarm.hour_24 == 7
    assert command.alarm.purpose == "کام"


@pytest.mark.parametrize(
    "time_word",
    ["بجے", "بجی", "بڑھے", "بڑھی"],
)
def test_fix3_alarm_time_word_class_parses(time_word):
    """Every member of the Whisper time-word class parses as 07:00."""
    parsed = parse_alarm_text(
        f"الارم لگا دو، صبح سات {time_word}، کام کے لیے"
    )
    assert parsed.complete
    assert parsed.hour_24 == 7
    assert parsed.purpose == "کام"


def test_fix3_normalise_sath_time_word_variants():
    """The "ساتھ" pair fix rewrites every time-word variant to
    "سات بجے" — and a real "بڑھے" elsewhere is untouched."""
    assert normalize_transcript("ساتھ بجی") == "سات بجے"
    assert normalize_transcript("ساتھ بڑھی") == "سات بجے"
    assert normalize_transcript("قیمتیں بڑھے") == "قیمتیں بڑھے"


# ----------------------------------------------------------------------
# Phase 7 FIXES, round 4 — live sample 4 (2026-11-30)
#
# Round 3's re-probe went 3/4 and round 4 went 0/4 — every sample
# mangles the SAME utterances differently. Round 4's four:
#   "یونیکا کو بلاؤ" -> "یعنی کا کو بلاو" (name split as یعنی کا)
#   "ہے یونیک" -> "کی یونی" ("ہے" as کی, name as یونی)
#   "... صبح سات بجے ..." -> "... سب ساتھ بجے ..." (صبح as سب)
#   "مجھے یونیکا سے بات کرنی ہے" -> "مجھے یہنی کا سے بات کرنی ہے"
# The fixes generalise to the classes: two-token name splits of the
# shape ی?نی + کا (یونی/یعنی/یہنی کا), "کی" as a rendering of "ہے"
# before a name-like token, and "سب" before an hour word as "صبح"
# (alarm-context only).
# ----------------------------------------------------------------------

@pytest.mark.parametrize(
    "text",
    [
        "یعنی کا کو بلاو",
        "یہنی کا کو بلاؤ",
        "مجھے یہنی کا سے بات کرنی ہے",
        "مجھے یعنی کا سے بات کر لی ہے",
    ],
)
def test_fix4_split_name_variants_route_switch(text):
    """Live sample 4: two-token name splits route to switch/unica."""
    command = parse_voice_command(text)
    assert command is not None
    assert command.action == "switch_persona"
    assert command.target == "unica"


def test_fix4_ki_yuni_wakes():
    """Live sample 4, utterance 2: "کی یونی" wakes ("کی" is Whisper's
    rendering of "ہے"); "کی" + a non-name word does not."""
    assert detect_wake_word("کی یونی") is True
    assert detect_wake_word("کی یونی", armed=True) is True
    assert detect_wake_word("کی بات ہے", armed=True) is False
    assert strip_wake_word("کی یونی، الارم لگا دو") == "الارم لگا دو"


def test_fix4_subh_as_sab_alarm_routes():
    """Live sample 4, utterance 3: "آلرم لگا دو سب ساتھ بجے کام کے
    لئے" (صبح as سب) routes to set_alarm, complete, 07:00, "کام"."""
    command = parse_voice_command("آلرم لگا دو سب ساتھ بجے کام کے لئے")
    assert command is not None
    assert command.action == "set_alarm"
    assert command.alarm.complete
    assert command.alarm.hour_24 == 7
    assert command.alarm.purpose == "کام"


@pytest.mark.parametrize(
    "text",
    [
        "یعنی کا مطلب کیا ہے",
        "سب سات بجے آئیں گے",
    ],
)
def test_fix4_split_name_and_sab_are_not_commands(text):
    """The new tolerances stay gated: a split name without the call
    construction, and "سب" outside an alarm request, route nothing."""
    assert parse_voice_command(text) is None
