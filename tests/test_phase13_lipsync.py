"""Phase 13 voice tests (re-audit items 8, 15, 76).

- Item 8: lip-sync viseme timeline (Urdu + English) + facial
  expression state machine.
- Item 76: discrete mute control — persisted setting + muted TTS
  produces no audio output path (no provider is even called).
- Item 15 (licences) is documentation, not code: see
  ``documentation/voice-licences.md``.

No live provider is called: TTS is stubbed with a fake Edge client
that records every call. No network, no model download.
"""

from __future__ import annotations

import asyncio
import functools

import pytest

from voice.expressions import (
    EMOTIONS,
    ExpressionMachine,
    ExpressionParams,
    emotion_for_message,
    emotion_for_mood,
    sentiment_of,
)
from voice.lipsync import (
    VISEMES,
    build_viseme_timeline,
    detect_script,
    estimate_duration_s,
    graphemes_for_word,
    timeline_duration_s,
)
from voice.service import VoiceService
from voice.settings import (
    VoiceSettings,
    is_muted,
    load_voice_settings,
    parse_muted,
)
from voice.tts import GeminiTTSClient, TTSService


def _run(coro_fn):
    """Run an async test without pytest-asyncio (not a project dep)."""

    @functools.wraps(coro_fn)
    def wrapper(*args, **kwargs):
        return asyncio.run(coro_fn(*args, **kwargs))

    return wrapper


class _FakeEdge:
    """Edge stand-in: yields one fake chunk and records every call."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    async def stream_audio(self, text, voice_id, rate=1.0, volume=1.0, pitch=1.0):
        self.calls.append((text, voice_id))
        yield b"FAKEAUDIO"


class _FailingPiper:
    def describe(self):
        return {"name": "piper-tts", "role": "local-fallback", "configured": False}

    async def stream_audio(self, persona, text, rate=1.0, volume=1.0, pitch=1.0):
        raise RuntimeError("piper must not be reached in these tests")


def _service_with_fake_edge():
    fake_edge = _FakeEdge()
    tts = TTSService(
        edge_client=fake_edge,
        gemini_client=GeminiTTSClient(api_key=""),
        piper_client=_FailingPiper(),
    )
    return VoiceService(tts=tts), fake_edge


# ----------------------------------------------------------------------
# Item 8 — lip sync
# ----------------------------------------------------------------------

URDU_SAMPLE = "السلام علیکم، آپ کیسے ہیں؟"
ENGLISH_SAMPLE = "Hello, how are you today?"


def test_lipsync_urdu_sample_has_frames_for_every_word():
    frames = build_viseme_timeline(URDU_SAMPLE)
    assert frames, "Urdu sample produced no viseme frames"
    words = {frame.word for frame in frames}
    for word in ("السلام", "علیکم،", "آپ", "کیسے", "ہیں؟"):
        assert word in words, f"word {word!r} has no viseme frame"
    assert all(frame.viseme in VISEMES for frame in frames)
    assert all(frame.end_s > frame.start_s for frame in frames)


def test_lipsync_english_sample_has_frames_for_every_word():
    frames = build_viseme_timeline(ENGLISH_SAMPLE)
    assert frames, "English sample produced no viseme frames"
    words = {frame.word for frame in frames}
    for word in ("Hello,", "how", "are", "you", "today?"):
        assert word in words, f"word {word!r} has no viseme frame"
    assert all(frame.viseme in VISEMES for frame in frames)


def test_lipsync_urdu_letters_map_to_expected_visemes():
    # ب/پ/م lips-closed; س sibilant; ک velar; و rounded vowel.
    assert graphemes_for_word("باب")[0][1] == "PP"
    assert graphemes_for_word("سلام")[0][1] == "SS"
    assert graphemes_for_word("کتاب")[0][1] == "KK"
    assert graphemes_for_word("وہ")[0][1] == "U"
    # Diacritics and do-chashmi he add no frame of their own.
    assert len(graphemes_for_word("مَیں")) == len(graphemes_for_word("میں"))


def test_lipsync_english_digraphs():
    assert graphemes_for_word("think")[0][1] == "TH"
    assert graphemes_for_word("phone")[0][1] == "FF"
    assert graphemes_for_word("chair")[0][1] == "CH"
    assert graphemes_for_word("sing")[2][1] == "KK"  # ng -> KK


def test_lipsync_timing_is_monotonic_and_matches_estimate():
    for text in (URDU_SAMPLE, ENGLISH_SAMPLE, "a b c"):
        frames = build_viseme_timeline(text)
        previous_end = 0.0
        for frame in frames:
            assert frame.start_s >= previous_end - 0.001
            assert frame.end_s > frame.start_s
            previous_end = frame.end_s
        assert timeline_duration_s(frames) == pytest.approx(
            estimate_duration_s(text), abs=0.06
        )


def test_lipsync_faster_rate_is_shorter():
    slow = estimate_duration_s(ENGLISH_SAMPLE, rate=1.0)
    fast = estimate_duration_s(ENGLISH_SAMPLE, rate=2.0)
    assert 0 < fast < slow
    assert build_viseme_timeline(ENGLISH_SAMPLE, rate=2.0)[-1].end_s < slow


def test_lipsync_empty_text_is_safe():
    assert build_viseme_timeline("") == []
    assert build_viseme_timeline("   \n\t") == []
    assert estimate_duration_s("") == 0.0
    assert timeline_duration_s([]) == 0.0


def test_lipsync_bad_rate_rejected():
    with pytest.raises(ValueError):
        build_viseme_timeline("hello", rate=0.1)
    with pytest.raises(ValueError):
        build_viseme_timeline("hello", rate=5.0)


def test_lipsync_mixed_urdu_english_sentence():
    frames = build_viseme_timeline("السلام علیکم hello دوست")
    assert {frame.word for frame in frames} == {
        "السلام",
        "علیکم",
        "hello",
        "دوست",
    }
    assert detect_script("دوست") == "ur"
    assert detect_script("hello") == "en"


def test_lipsync_digits_and_punctuation_produce_no_fake_frame():
    frames = build_viseme_timeline("hello 123 !!!")
    assert all(frame.word == "hello" for frame in frames)
    assert frames


# ----------------------------------------------------------------------
# Item 8 — facial expressions
# ----------------------------------------------------------------------

def test_expressions_all_presets_are_in_range():
    for name, params in EMOTIONS.items():
        assert isinstance(params, ExpressionParams), name
        clamped = params.clamped()
        assert clamped == params, f"preset {name} has an out-of-range field"
        assert -1.0 <= params.head_tilt <= 1.0


def test_expressions_sentiment_urdu_and_english():
    assert sentiment_of("میں بہت خوش ہوں") == "happy"
    assert sentiment_of("I am very sad today") == "sad"
    assert sentiment_of("مجھے بہت غصہ آ رہا ہے") == "angry"
    assert sentiment_of("واہ، کیا بات ہے") == "surprised"
    assert sentiment_of("") == "neutral"
    assert sentiment_of("the meeting is at three") == "neutral"


def test_expressions_message_falls_back_to_persona_default():
    assert emotion_for_message("the meeting is at three", "unica") == "warm"
    assert emotion_for_message("the meeting is at three", "unique") == "neutral"
    assert emotion_for_message("I am very sad today", "unica") == "sad"


def test_expressions_unknown_emotion_rejected():
    with pytest.raises(ValueError):
        ExpressionMachine("ecstatic")
    assert emotion_for_mood("nonsense-mood") == "neutral"


def test_expressions_transition_moves_towards_target():
    machine = ExpressionMachine("neutral")
    machine.set_emotion("happy")
    start_distance = machine.current.distance_to(machine.target)
    assert start_distance > 0.3
    previous = start_distance
    for _ in range(5):
        machine.step()
        distance = machine.current.distance_to(machine.target)
        assert distance < previous, "transition must shrink the gap each step"
        previous = distance
    settled = machine.settle()
    assert settled.distance_to(machine.target) < 0.01
    assert machine.current.smile > 0.8


def test_expressions_react_to_message_changes_target():
    machine = ExpressionMachine("neutral")
    emotion = machine.react_to_message("میں بہت خوش ہوں")
    assert emotion == "happy"
    assert machine.emotion == "happy"
    machine.settle()
    assert machine.current.smile > 0.8


def test_expressions_persona_mood():
    machine = ExpressionMachine("neutral")
    machine.set_mood("serious")
    assert machine.emotion == "neutral"
    machine.set_mood("warm")
    assert machine.emotion == "warm"


# ----------------------------------------------------------------------
# Item 76 — mute control
# ----------------------------------------------------------------------

def test_mute_parses_stored_values():
    assert parse_muted("true") is True
    assert parse_muted("1") is True
    assert parse_muted("FALSE") is False
    assert parse_muted("0") is False
    assert parse_muted("maybe") is None
    assert parse_muted(None) is None


def test_mute_settings_round_trip_through_prefs():
    muted = VoiceSettings(persona="unique", muted=True)
    prefs = muted.to_prefs()
    assert prefs["voice.unique.muted"] == "true"
    loaded = load_voice_settings("unique", prefs)
    assert loaded.muted is True
    assert loaded.rate == muted.rate  # other fields survive the round trip
    unmuted = VoiceSettings(persona="unique", muted=False)
    assert load_voice_settings("unique", unmuted.to_prefs()).muted is False


def test_mute_defaults_off_and_bad_row_ignored():
    assert load_voice_settings("unique", {}).muted is False
    assert load_voice_settings("unique", {"voice.unique.muted": "banana"}).muted is False
    assert is_muted("unique", {"voice.unique.muted": "true"}) is True
    assert is_muted("unique", {}) is False


def test_mute_service_update_settings():
    service, _ = _service_with_fake_edge()
    updated = service.update_settings("unique", muted=True)
    assert updated.muted is True
    assert "voice.unique.muted" in updated.to_prefs()
    with pytest.raises(ValueError):
        service.update_settings("unique", muted="yes")
    kept = service.update_settings(
        "unique", prefs={"voice.unique.muted": "true"}
    )
    assert kept.muted is True


def test_mute_status_payload_reports_muted():
    service, _ = _service_with_fake_edge()
    status = service.status(prefs={"voice.unique.muted": "true"})
    by_name = {p["name"]: p for p in status["personas"]}
    assert by_name["unique"]["muted"] is True
    assert by_name["unica"]["muted"] is False


@_run
async def test_muted_synthesize_yields_nothing_and_calls_no_provider():
    service, fake_edge = _service_with_fake_edge()
    settings = VoiceSettings(persona="unique", muted=True)
    chunks = [chunk async for chunk in service.synthesize(settings, "hello")]
    assert chunks == []
    assert fake_edge.calls == [], "muted TTS must not call any provider"


@_run
async def test_unmuted_synthesize_still_calls_provider():
    service, fake_edge = _service_with_fake_edge()
    settings = VoiceSettings(persona="unique", muted=False)
    chunks = [chunk async for chunk in service.synthesize(settings, "hello")]
    assert len(chunks) == 1
    assert chunks[0][0] == "edge-tts"
    assert chunks[0][2] == b"FAKEAUDIO"
    assert len(fake_edge.calls) == 1


@_run
async def test_muted_synthesize_with_lipsync_has_no_audio_path():
    service, fake_edge = _service_with_fake_edge()
    settings = VoiceSettings(persona="unique", muted=True)
    result = await service.synthesize_with_lipsync(settings, "hello world")
    assert result["muted"] is True
    assert result["audio"] == b""
    assert result["provider"] is None
    assert result["visemes"] == []
    assert result["duration_s"] == 0.0
    assert fake_edge.calls == []
    assert result["emotion"] in EMOTIONS
    assert set(result["expression"]) == {
        "brow_raise", "brow_furrow", "eye_open", "smile",
        "mouth_open", "head_tilt", "head_nod",
    }


@_run
async def test_unmuted_synthesize_with_lipsync_returns_audio_and_timeline():
    service, fake_edge = _service_with_fake_edge()
    settings = VoiceSettings(persona="unica", muted=False)
    result = await service.synthesize_with_lipsync(
        settings, "Hello, how are you today?"
    )
    assert result["muted"] is False
    assert result["provider"] == "edge-tts"
    assert result["audio"] == b"FAKEAUDIO"
    assert result["visemes"], "unmuted reply must carry a viseme timeline"
    starts = [frame["start_s"] for frame in result["visemes"]]
    assert starts == sorted(starts)
    assert result["duration_s"] == pytest.approx(
        result["visemes"][-1]["end_s"]
    )
    assert len(fake_edge.calls) == 1


@_run
async def test_synthesize_with_lipsync_empty_text_is_safe():
    service, fake_edge = _service_with_fake_edge()
    settings = VoiceSettings(persona="unique", muted=False)
    result = await service.synthesize_with_lipsync(settings, "   ")
    assert result["visemes"] == []
    assert result["duration_s"] == 0.0
    # Empty text still went to the provider (existing TTS behaviour for
    # empty text is the provider's error, not this layer's concern);
    # the timeline layer itself must not crash.
    assert len(fake_edge.calls) == 1
