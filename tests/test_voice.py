"""Voice conversation system tests (Master Plan 1, Phase 11, plan §10).

Covers: energy VAD (silence vs speech, utterance collection),
per-persona voice settings (validation + persistence), the Edge TTS
rate/volume/pitch mapping, the TTS fallback chain (honest when no
key), the conversation session (transcribe → brain → speak, plus
barge-in interruption), and the API surface
(``/api/voice/status``, ``/api/voice/settings``,
``/api/voice/synthesize``, ``/ws/voice``) including the 401/403
paths.

Live tests (marked with the ``live`` reason in their skip messages)
hit the real providers and are skipped — never faked — when the
environment cannot reach them:
- Edge TTS synthesis is skipped when its WebSocket handshake fails
  (this VM: HTTP 403 — see documentation/voice.md).
- Piper synthesis downloads its voice model once (~65 MB) and is
  skipped when that download fails.
- Whisper transcription downloads the ``base`` model once (~145 MB)
  and is skipped when that download fails.
"""

from __future__ import annotations

import asyncio
import io
import json
import math
import struct
import wave

import pytest

from voice.edge_tts_client import pitch_to_edge, rate_to_edge, volume_to_edge
from voice.errors import STTUnavailable, TTSError
from voice.session import VoiceSession
from voice.settings import VoiceSettings, load_voice_settings, validate_settings
from voice.stt import Transcription, WhisperSTT
from voice.tts import TTSService
from voice.vad import FRAME_BYTES, EnergyVAD, UtteranceCollector


# ----------------------------------------------------------------------
# helpers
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
    # Register the owner FIRST so "guest" is genuinely a non-owner.
    _register_and_login(client, "owner")
    return _register_and_login(client, "guest", "Password123")


def _tone_frame(amplitude: int = 8000, freq: float = 440.0) -> bytes:
    """One 20 ms 16 kHz PCM frame of a sine tone (loud enough for VAD)."""
    samples = [
        int(amplitude * math.sin(2 * math.pi * freq * i / 16000))
        for i in range(320)
    ]
    return struct.pack("<320h", *samples)


def _silence_frame() -> bytes:
    return b"\x00" * FRAME_BYTES


def _resample_pcm16(pcm: bytes, src_rate: int, dst_rate: int = 16000) -> bytes:
    """Linear-interpolation resample of 16-bit mono PCM (test helper)."""
    src = struct.unpack(f"<{len(pcm) // 2}h", pcm)
    if src_rate == dst_rate or not src:
        return pcm
    ratio = src_rate / dst_rate
    out = []
    for i in range(int(len(src) / ratio)):
        pos = i * ratio
        lo = int(pos)
        frac = pos - lo
        hi = min(lo + 1, len(src) - 1)
        out.append(int(src[lo] * (1 - frac) + src[hi] * frac))
    return struct.pack(f"<{len(out)}h", *out)


def _wav_pcm16_16k(wav_bytes: bytes) -> bytes:
    """Decode a WAV file to 16 kHz mono PCM16 (test helper)."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        frames = handle.readframes(handle.getnframes())
    assert width == 2
    if channels == 2:
        samples = struct.unpack(f"<{len(frames) // 2}h", frames)
        frames = struct.pack(f"<{len(samples) // 2}h", *samples[::2])
    return _resample_pcm16(frames, rate)


# ----------------------------------------------------------------------
# VAD
# ----------------------------------------------------------------------

def test_vad_silence_is_not_speech():
    vad = EnergyVAD()
    assert vad.is_speech(_silence_frame()) is False
    assert vad.frame_rms(_silence_frame()) == 0.0


def test_vad_tone_is_speech():
    vad = EnergyVAD()
    assert vad.is_speech(_tone_frame()) is True
    assert vad.frame_rms(_tone_frame()) > 1000


def test_vad_adapts_to_quiet_room_but_still_hears_speech():
    vad = EnergyVAD()
    for _ in range(100):
        assert vad.is_speech(_silence_frame()) is False
    assert vad.is_speech(_tone_frame()) is True


def test_utterance_collector_speech_then_silence():
    collector = UtteranceCollector(silence_ms=200)
    events = []
    for _ in range(15):
        event, _ = collector.feed(_tone_frame())
        if event:
            events.append(event)
    assert "speech_start" in events
    utterance = None
    for _ in range(30):
        event, data = collector.feed(_silence_frame())
        if event == "speech_end":
            utterance = data
            break
    assert utterance is not None
    assert len(utterance) >= 15 * FRAME_BYTES  # speech + leading context
    assert collector.in_speech is False


def test_utterance_collector_discards_clicks():
    collector = UtteranceCollector(silence_ms=200, min_speech_ms=200)
    for _ in range(3):  # 60 ms — too short to be speech
        collector.feed(_tone_frame())
    ended = False
    for _ in range(30):
        event, _ = collector.feed(_silence_frame())
        if event == "speech_end":
            ended = True
    assert ended is False


# ----------------------------------------------------------------------
# Voice settings
# ----------------------------------------------------------------------

def test_settings_defaults_come_from_persona_definitions():
    unica = load_voice_settings("unica")
    assert unica.voice_id == "ur-PK-UzmaNeural"
    assert unica.fallback_voice_id == "Sulafat"
    assert unica.rate == 1.0 and unica.volume == 1.0 and unica.pitch == 1.0
    unique = load_voice_settings("unique")
    assert unique.voice_id == "ur-PK-AsadNeural"
    assert unique.fallback_voice_id == "Salman"


def test_settings_prefs_override_defaults():
    prefs = {"voice.unica.rate": "1.25", "voice.unica.volume": "0.8"}
    settings = load_voice_settings("unica", prefs)
    assert settings.rate == 1.25
    assert settings.volume == 0.8
    assert settings.pitch == 1.0  # untouched default


def test_settings_bad_pref_values_are_ignored():
    prefs = {"voice.unica.rate": "not-a-number", "voice.unica.volume": "99"}
    settings = load_voice_settings("unica", prefs)
    assert settings.rate == 1.0
    assert settings.volume == 1.0


def test_settings_validation_ranges():
    validate_settings(0.5, 0.0, 0.5)
    validate_settings(2.0, 1.0, 2.0)
    with pytest.raises(ValueError):
        validate_settings(0.4, 1.0, 1.0)
    with pytest.raises(ValueError):
        validate_settings(1.0, 1.5, 1.0)
    with pytest.raises(ValueError):
        validate_settings(1.0, 1.0, 2.5)


def test_settings_to_prefs_round_trip():
    settings = VoiceSettings(persona="unique", rate=1.5, volume=0.6, pitch=0.9)
    restored = load_voice_settings("unique", settings.to_prefs())
    assert restored == settings


def test_settings_unknown_persona_raises():
    with pytest.raises(ValueError):
        load_voice_settings("danial")


# ----------------------------------------------------------------------
# Edge TTS parameter mapping
# ----------------------------------------------------------------------

def test_edge_rate_volume_pitch_mapping():
    assert rate_to_edge(1.0) == "+0%"
    assert rate_to_edge(1.25) == "+25%"
    assert rate_to_edge(0.8) == "-20%"
    assert volume_to_edge(1.0) == "+0%"
    assert volume_to_edge(0.5) == "-50%"
    assert pitch_to_edge(1.0) == "+0Hz"
    assert pitch_to_edge(1.1) == "+10Hz"


def test_edge_handshake_stall_fails_fast(monkeypatch):
    """Phase 14 fix: a stalled Edge handshake must fail in seconds,
    not burn the whole 120 s session timeout.

    A local blackhole server accepts the TCP connection and then never
    answers — the shape of the 2026-11-29 stall (synthesize took 88 s
    before Piper spoke). With the socket-phase timeouts patched small
    for the test, the client must raise TTSError within 10 s, so the
    fallback chain can speak instead of the user waiting a minute.
    """
    import socket
    import threading
    import time

    import voice.edge_tts_client as edge_mod
    from voice.edge_tts_client import EdgeTTSClient

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    stop = threading.Event()

    def _blackhole():
        try:
            conn, _ = server.accept()
            while not stop.is_set():
                time.sleep(0.1)
            conn.close()
        except OSError:
            pass
        finally:
            server.close()

    thread = threading.Thread(target=_blackhole, daemon=True)
    thread.start()
    monkeypatch.setattr(edge_mod, "WSS_URL", f"ws://127.0.0.1:{port}/")
    monkeypatch.setattr(edge_mod, "resolve_proxy", lambda: None)
    monkeypatch.setattr(edge_mod, "_EDGE_CONNECT_TIMEOUT_S", 2)
    monkeypatch.setattr(edge_mod, "_EDGE_SOCK_READ_TIMEOUT_S", 2)

    async def _drain():
        client = EdgeTTSClient()
        async for _chunk in client.stream_audio("hello", "ur-PK-UzmaNeural"):
            pass

    start = time.monotonic()
    try:
        with pytest.raises(TTSError):
            asyncio.run(_drain())
    finally:
        stop.set()
        thread.join(timeout=5)
    elapsed = time.monotonic() - start
    assert elapsed < 10, f"stalled handshake took {elapsed:.1f}s — fallback delayed"


# ----------------------------------------------------------------------
# TTS fallback chain (stubs — no network)
# ----------------------------------------------------------------------

class _FailingEdge:
    async def stream_audio(self, text, voice_id, rate=1.0, volume=1.0, pitch=1.0):
        raise TTSError("Edge TTS failed: WSServerHandshakeError: 403")
        yield b""  # unreachable; keeps this an async generator


class _UnconfiguredGemini:
    configured = False

    async def stream_audio(self, text, voice_id, rate=1.0, volume=1.0, pitch=1.0):
        raise AssertionError("unconfigured Gemini must never be called")
        yield b""


class _FakeEdge:
    def __init__(self, chunks):
        self.chunks = chunks

    async def stream_audio(self, text, voice_id, rate=1.0, volume=1.0, pitch=1.0):
        for chunk in self.chunks:
            yield chunk


class _FakePiper:
    def __init__(self, chunks):
        self.chunks = chunks

    def describe(self):
        return {"name": "piper-tts", "role": "local-fallback", "configured": True}

    async def stream_audio(self, persona, text, rate=1.0, volume=1.0, pitch=1.0):
        for chunk in self.chunks:
            yield chunk


@_run
async def test_tts_chain_uses_primary_when_it_works():
    service = TTSService(edge_client=_FakeEdge([b"\xff\xfbAAA", b"\xff\xfbBBB"]))
    settings = load_voice_settings("unica")
    out = [(p, m, c) async for p, m, c in service.synthesize(settings, "hello")]
    assert out[0][0] == "edge-tts"
    assert out[0][1] == "audio/mpeg"
    assert b"".join(c for _, _, c in out) == b"\xff\xfbAAA\xff\xfbBBB"


@_run
async def test_tts_chain_falls_back_to_piper_and_names_missing_gemini_key():
    service = TTSService(
        edge_client=_FailingEdge(),
        gemini_client=_UnconfiguredGemini(),
        piper_client=_FakePiper([b"RIFF....WAVE"]),
    )
    settings = load_voice_settings("unica")
    out = [(p, m, c) async for p, m, c in service.synthesize(settings, "hello")]
    assert out[0][0] == "piper-tts"
    assert out[0][1] == "audio/wav"


@_run
async def test_tts_chain_names_every_failure_when_all_fail():
    class _FailingPiper:
        async def stream_audio(self, persona, text, rate=1.0, volume=1.0, pitch=1.0):
            raise TTSError("Piper voice download failed: boom")
            yield b""

    service = TTSService(
        edge_client=_FailingEdge(),
        gemini_client=_UnconfiguredGemini(),
        piper_client=_FailingPiper(),
    )
    settings = load_voice_settings("unica")
    with pytest.raises(TTSError) as excinfo:
        async for _ in service.synthesize(settings, "hello"):
            pass
    message = str(excinfo.value)
    assert "edge-tts" in message
    assert "fallback unavailable: no API key" in message
    assert "piper-tts" in message


def test_tts_describe_providers_is_honest_without_key():
    service = TTSService(edge_client=_FakeEdge([]), piper_client=_FakePiper([]))
    providers = {p["name"]: p for p in service.describe_providers()}
    assert providers["edge-tts"]["configured"] is True
    assert providers["gemini-tts"]["configured"] is False
    assert "no API key" in providers["gemini-tts"]["note"]
    assert "piper-tts" in providers


# ----------------------------------------------------------------------
# STT (unit-level; live round-trip below)
# ----------------------------------------------------------------------

def test_stt_wrong_sample_rate_is_an_honest_error():
    stt = WhisperSTT("tiny")
    with pytest.raises(STTUnavailable, match="16000 Hz"):
        stt.transcribe_pcm(b"\x00\x00" * 100, sample_rate=8000)


def test_stt_empty_pcm_is_empty_text():
    stt = WhisperSTT("tiny")
    assert stt.transcribe_pcm(b"").text == ""


def test_stt_describe_does_not_load_the_model():
    from voice.stt import describe

    info = describe("base")
    assert info["provider"] == "faster-whisper"
    assert info["model"] == "base"
    assert info["configured"] is True


# ----------------------------------------------------------------------
# Conversation session (stubs — no network, no model)
# ----------------------------------------------------------------------

class _StubSTT:
    def __init__(self, text="What is the capital of France?"):
        self.text = text

    def transcribe_pcm(self, pcm):
        return Transcription(text=self.text, language="en")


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


@_run
async def test_session_transcribes_and_speaks_reply():
    async def answer(text, persona):
        assert text == "What is the capital of France?"
        return "Paris is the capital of France."

    session = VoiceSession(
        persona="unica",
        settings=load_voice_settings("unica"),
        stt=_StubSTT(),
        tts=_HoldingTTS(),
        answer=answer,
    )
    assert session.start_listening() == {"type": "state", "state": "listening"}
    events = []
    for _ in range(15):
        events += await session.feed_audio(_tone_frame())
    assert any(e["type"] == "speech_start" for e in events)
    for _ in range(45):  # silence ends the utterance
        events += await session.feed_audio(_silence_frame())
        if any(e["type"] == "transcript" for e in events):
            break
    by_type = {e["type"]: e for e in events}
    assert by_type["transcript"]["text"] == "What is the capital of France?"
    assert by_type["reply"]["text"] == "Paris is the capital of France."
    assert session.state == "speaking"
    media_type, chunk = await asyncio.wait_for(session.audio_queue.get(), timeout=5)
    assert media_type == "audio/mpeg"
    assert chunk == b"fake-chunk-1"
    session.tts.released.set()
    media_type, chunk = await asyncio.wait_for(session.audio_queue.get(), timeout=5)
    assert chunk == b"fake-chunk-2"
    media_type, end = await asyncio.wait_for(session.audio_queue.get(), timeout=5)
    assert end is None
    assert session.state == "listening"


@_run
async def test_session_barge_in_cancels_speech():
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
    for _ in range(15):
        await session.feed_audio(_tone_frame())
    for _ in range(45):
        events = await session.feed_audio(_silence_frame())
        if any(e["type"] == "reply" for e in events):
            break
    assert session.state == "speaking"
    await asyncio.wait_for(tts.started.wait(), timeout=5)
    # The user starts talking over the reply: barge-in.
    events = []
    for _ in range(15):
        events += await session.feed_audio(_tone_frame())
    assert any(e["type"] == "interrupted" for e in events)
    assert session.state == "listening"
    # The held TTS task was cancelled — releasing it must not revive audio.
    tts.released.set()
    await asyncio.sleep(0.1)
    assert session.audio_queue.empty()
    await session.stop()


@_run
async def test_session_empty_transcript_answers_nothing():
    calls = []

    async def answer(text, persona):
        calls.append(text)
        return "should not happen"

    session = VoiceSession(
        persona="unica",
        settings=load_voice_settings("unica"),
        stt=_StubSTT("   "),
        tts=_HoldingTTS(),
        answer=answer,
    )
    session.start_listening()
    events = []
    for _ in range(15):
        events += await session.feed_audio(_tone_frame())
    for _ in range(45):
        events += await session.feed_audio(_silence_frame())
        if any(e["type"] == "transcript" for e in events):
            break
    assert calls == []
    assert any(e["type"] == "transcript" and e["text"] == "" for e in events)


# ----------------------------------------------------------------------
# API: status + settings
# ----------------------------------------------------------------------

def test_voice_status_requires_auth(client):
    assert client.get("/api/voice/status").status_code == 401


def test_voice_status_forbidden_for_non_owner(client):
    assert client.get("/api/voice/status", headers=_guest_headers(client)).status_code == 403


def test_voice_status_owner_payload(client):
    data = client.get("/api/voice/status", headers=_owner_headers(client)).json()
    providers = {p["name"]: p for p in data["tts_providers"]}
    assert providers["edge-tts"]["role"] == "primary"
    assert providers["edge-tts"]["configured"] is True
    assert providers["gemini-tts"]["role"] == "fallback"
    assert providers["gemini-tts"]["configured"] is False
    assert "no API key" in providers["gemini-tts"]["note"]
    assert providers["piper-tts"]["role"] == "local-fallback"
    assert data["stt"]["provider"] == "faster-whisper"
    # The STT model follows the live resource profile (T-9): "small"
    # on standard/high, "tiny" on low — so pin the model the live
    # profile selects, not a fixed value. Under full-suite memory
    # pressure the profile measures low and the model is "tiny"
    # (Phase 13 full-suite run); the shipped default on a standard
    # profile is still "small".
    from performance.profiles import describe_profile, select_whisper_model

    assert data["stt"]["model"] == select_whisper_model(describe_profile()["profile"])
    assert data["vad"]["type"] == "energy-based"
    assert data["transport"]["audio_format"] == "16 kHz mono PCM16"
    personas = {p["name"]: p for p in data["personas"]}
    assert personas["unique"]["voice_id"] == "ur-PK-AsadNeural"
    assert personas["unica"]["voice_id"] == "ur-PK-UzmaNeural"
    assert personas["unique"]["rate"] == 1.0


def test_voice_settings_auth_and_validation(client):
    assert client.post("/api/voice/settings", json={"persona": "unica", "rate": 1.2}).status_code == 401
    guest = _guest_headers(client)
    assert client.post("/api/voice/settings", json={"persona": "unica", "rate": 1.2}, headers=guest).status_code == 403
    owner = _owner_headers(client)
    assert client.post("/api/voice/settings", json={"persona": "danial", "rate": 1.2}, headers=owner).status_code == 400
    assert client.post("/api/voice/settings", json={"persona": "unica", "rate": 3.0}, headers=owner).status_code == 400
    assert client.post("/api/voice/settings", json={"persona": "unica", "volume": -0.5}, headers=owner).status_code == 400
    assert client.post("/api/voice/settings", json={"persona": "unica"}, headers=owner).status_code == 400


def test_voice_settings_persist(client):
    owner = _owner_headers(client)
    updated = client.post(
        "/api/voice/settings",
        json={"persona": "unica", "rate": 1.25, "volume": 0.8},
        headers=owner,
    )
    assert updated.status_code == 200
    assert updated.json()["rate"] == 1.25
    assert updated.json()["volume"] == 0.8
    assert updated.json()["pitch"] == 1.0
    status = client.get("/api/voice/status", headers=owner).json()
    unica = {p["name"]: p for p in status["personas"]}["unica"]
    assert unica["rate"] == 1.25
    assert unica["volume"] == 0.8
    # The other persona is untouched.
    unique = {p["name"]: p for p in status["personas"]}["unique"]
    assert unique["rate"] == 1.0


# ----------------------------------------------------------------------
# API: one-shot synthesis
# ----------------------------------------------------------------------

def test_synthesize_auth_and_validation(client):
    assert client.post("/api/voice/synthesize", json={"text": "hello"}).status_code == 401
    guest = _guest_headers(client)
    assert client.post("/api/voice/synthesize", json={"text": "hello"}, headers=guest).status_code == 403
    owner = _owner_headers(client)
    assert client.post("/api/voice/synthesize", json={"text": "   "}, headers=owner).status_code == 400
    assert client.post("/api/voice/synthesize", json={"text": "hello", "persona": "danial"}, headers=owner).status_code == 400
    assert client.post("/api/voice/synthesize", json={"text": "hello", "rate": 9}, headers=owner).status_code == 400


def test_synthesize_with_stubbed_provider(client, monkeypatch):
    async def _fake_synth(self, settings, text):
        yield "edge-tts", "audio/mpeg", b"\xff\xfb" + b"\x00" * 100

    monkeypatch.setattr(TTSService, "synthesize", _fake_synth)
    owner = _owner_headers(client)
    response = client.post(
        "/api/voice/synthesize", json={"text": "hello"}, headers=owner
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("audio/mpeg")
    assert response.headers["x-voice-provider"] == "edge-tts"
    assert response.content[:2] == b"\xff\xfb"


def test_synthesize_all_providers_down_is_502_not_fake_audio(client, monkeypatch):
    async def _failing_synth(self, settings, text):
        raise TTSError("All TTS providers failed: edge-tts (boom)")
        yield b""

    monkeypatch.setattr(TTSService, "synthesize", _failing_synth)
    owner = _owner_headers(client)
    response = client.post(
        "/api/voice/synthesize", json={"text": "hello"}, headers=owner
    )
    assert response.status_code == 502
    assert "edge-tts" in response.json()["detail"]


def test_synthesize_live_real_voice(client):
    """Real synthesis through the full chain (Edge → Gemini → Piper).

    Skipped — never faked — when no provider can serve in this
    environment. In this VM Piper speaks (Edge's WebSocket is refused
    with HTTP 403, no Gemini key exists).
    """
    owner = _owner_headers(client)
    response = client.post(
        "/api/voice/synthesize",
        json={"text": "السلام علیکم، میں یونیکا ہوں۔", "persona": "unica"},
        headers=owner,
    )
    if response.status_code == 502:
        pytest.skip(f"live TTS unavailable: {response.json().get('detail')}")
    assert response.status_code == 200
    assert response.headers["x-voice-provider"] in ("edge-tts", "gemini-tts", "piper-tts")
    assert len(response.content) > 1000
    provider = response.headers["x-voice-provider"]
    if provider == "piper-tts":
        assert response.headers["content-type"].startswith("audio/wav")
        assert response.content[:4] == b"RIFF"
    else:
        assert response.headers["content-type"].startswith("audio/mpeg")
        assert response.content[:2] in (b"\xff\xfb", b"\xff\xf3", b"ID3")


# ----------------------------------------------------------------------
# API: WebSocket conversation
# ----------------------------------------------------------------------

def test_websocket_requires_owner_token(client):
    from starlette.testclient import WebSocketDisconnect

    # No token: the server closes the socket (4401) instead of
    # accepting it — TestClient raises on connect.
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/voice"):
            pass
    # Guest (second user, non-owner) token: same, with code 4403.
    _register_and_login(client, "owner")
    _register_and_login(client, "guest", "Password123")
    guest_token = client.post(
        "/api/auth/login", json={"username": "guest", "password": "Password123"}
    ).json()["token"]
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws/voice?token={guest_token}"):
            pass


def test_websocket_interrupt_without_speech_is_safe(client):
    owner = _owner_headers(client)
    token = client.post(
        "/api/auth/login", json={"username": "owner", "password": "Password123"}
    ).json()["token"]
    with client.websocket_connect(f"/ws/voice?token={token}") as ws:
        first = ws.receive_json()
        assert first == {"type": "state", "state": "listening"}
        ws.send_json({"type": "interrupt"})
        ws.send_json({"type": "bogus"})
        error = ws.receive_json()
        assert error["type"] == "error"
        ws.send_json({"type": "stop"})
        assert ws.receive_json() == {"type": "state", "state": "idle"}


def _urdu_word_overlap(transcript: str, expected: str, minimum: int = 5) -> bool:
    """True when at least ``minimum`` words of ``expected`` appear in
    the transcript. Piper's duration predictor is stochastic, so the
    same sentence yields slightly different audio each run and Whisper
    base mangles a word or two every time — measured on four runs of
    "میرا نام احمد ہے اور میں پاکستان سے ہوں۔": overlaps 7, 6, 7, 6 of
    9 words, with the proper noun "پاکستان" itself recognised only
    once ("قاکسان" / "پاکسان" / "پاکہ ساہن" otherwise). Asserting on
    one exact word is therefore flaky; a ≥5-of-9 word overlap still
    proves a genuine round-trip (a garbage transcription shares ~0–2
    words) without pretending Whisper is exact."""
    words = set(transcript.split())
    return sum(1 for word in expected.split() if word in words) >= minimum


def test_websocket_full_voice_turn_live(client):
    """Full loop over the socket with REAL audio: a Piper-synthesised
    Urdu sentence, resampled to 16 kHz PCM, fed frame by frame.

    Expects a transcript event (word-overlap with the spoken
    sentence — see :func:`_urdu_word_overlap`), a spoken reply, and
    streamed reply audio. Skipped when the local models cannot load
    (download blocked) — never faked.

    The test retries the whole turn (fresh synthesis + fresh socket)
    up to 3 times and passes as soon as any attempt meets ALL the
    criteria. The retry exists for the same stochastic Piper +
    Whisper base variance as the STT round-trip: measured overlaps
    across runs are 3–9 of 9, and one coordinator run of the sibling
    test scored only 3/9. The ≥5-of-9 bar is not lowered; the retry
    just stops one unlucky draw from failing a working pipeline.
    Failing honestly after 3 attempts still means the pipeline is
    broken.
    """
    from voice.piper_tts import PiperTTSClient

    owner = _owner_headers(client)
    token = client.post(
        "/api/auth/login", json={"username": "owner", "password": "Password123"}
    ).json()["token"]
    expected = "میرا نام احمد ہے اور میں پاکستان سے ہوں"
    attempts = []
    for _ in range(3):
        try:
            wav = asyncio.run(
                _collect_piper(PiperTTSClient(), "unica", "میرا نام احمد ہے اور میں پاکستان سے ہوں۔")
            )
        except TTSError as exc:
            pytest.skip(f"live Piper TTS unavailable: {exc}")
        pcm = _wav_pcm16_16k(wav)
        frames = [pcm[i : i + FRAME_BYTES] for i in range(0, len(pcm), FRAME_BYTES)]
        with client.websocket_connect(f"/ws/voice?token={token}") as ws:
            assert ws.receive_json() == {"type": "state", "state": "listening"}
            for frame in frames:
                ws.send_bytes(frame)
            for _ in range(45):  # silence ends the utterance
                ws.send_bytes(_silence_frame())
            transcript = None
            reply = None
            audio_started = False
            audio_bytes = 0
            audio_ended = False
            for _ in range(200):
                message = ws.receive()
                if isinstance(message, dict) and "text" in message:
                    data = json.loads(message["text"])
                    if data["type"] == "transcript":
                        transcript = data["text"]
                    elif data["type"] == "reply":
                        reply = data["text"]
                    elif data["type"] == "audio_start":
                        audio_started = True
                    elif data["type"] == "audio_end":
                        audio_ended = True
                        break
                elif isinstance(message, dict) and "bytes" in message:
                    audio_bytes += len(message["bytes"])
            ws.send_json({"type": "stop"})
        attempts.append(
            (transcript, reply, audio_started, audio_ended, audio_bytes)
        )
        if (
            transcript
            and _urdu_word_overlap(transcript, expected)
            and reply
            and audio_started
            and audio_ended
            and audio_bytes > 1000
        ):
            return
    detail = "; ".join(
        f"transcript={t!r} "
        f"overlap={sum(1 for w in expected.split() if w in (t or '').split())}/9 "
        f"reply={'yes' if r else 'no'} "
        f"audio_start={s} audio_end={e} audio_bytes={b}"
        for (t, r, s, e, b) in attempts
    )
    pytest.fail(
        "no attempt met all voice-turn criteria "
        f"(3 attempts: {detail})"
    )


async def _collect_piper(client, persona, text):
    chunks = []
    async for chunk in client.stream_audio(persona, text):
        chunks.append(chunk)
    return b"".join(chunks)


# ----------------------------------------------------------------------
# STT live round-trip (real Piper audio -> real Whisper)
# ----------------------------------------------------------------------

def test_stt_round_trip_urdu_live():
    """Piper speaks Urdu, Whisper transcribes it back.

    The sentence uses everyday words; the assertion is a word
    overlap (≥5 of 9 words — see :func:`_urdu_word_overlap`) rather
    than exact equality or one key word, because Whisper base on
    Piper's stochastic audio mangles a word or two every run
    (measured overlaps 7, 6, 7, 6 of 9; "پاکستان" recognised only
    once in four runs). Skipped when either local model cannot load.

    The test retries the synthesis + transcription up to 3 times and
    passes as soon as any attempt reaches the ≥5-of-9 bar. The retry
    exists because a single attempt is non-deterministic: Piper's
    duration predictor is stochastic, so the same sentence yields
    different audio each run, and Whisper base's errors vary with it
    — measured overlaps across runs are 3–9 of 9, and one coordinator
    run scored only 3/9 ("ویرا نام ایمت ہے اور اپنے پاہستان سنگلے",
    language probability 0.27). The bar itself is not lowered; the
    retry just stops one unlucky draw from failing a working
    pipeline. Failing honestly after 3 short attempts still means
    the pipeline is broken.
    """
    from voice.piper_tts import PiperTTSClient

    attempts = []
    for _ in range(3):
        try:
            wav = asyncio.run(
                _collect_piper(PiperTTSClient(), "unique", "میرا نام احمد ہے اور میں پاکستان سے ہوں۔")
            )
        except TTSError as exc:
            pytest.skip(f"live Piper TTS unavailable: {exc}")
        stt = WhisperSTT("base")
        try:
            result = stt.transcribe_bytes(wav, suffix=".wav")
        except STTUnavailable as exc:
            pytest.skip(f"live Whisper STT unavailable: {exc}")
        attempts.append(result)
        if result.language in ("ur", "hi") and _urdu_word_overlap(
            result.text, "میرا نام احمد ہے اور میں پاکستان سے ہوں"
        ):
            return
    detail = "; ".join(
        f"lang={r.language} text={r.text!r}" for r in attempts
    )
    pytest.fail(
        "no attempt reached the ≥5-of-9 word overlap bar "
        f"(3 attempts: {detail})"
    )
