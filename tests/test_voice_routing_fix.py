"""Voice-routing fix (Master Plan 2 v3, Phase 7 follow-up, 2026-11-30).

Whisper `small` was measured live (5 fresh Piper -> Whisper rounds,
fresh server + fresh DB each): 2/4, INVALID, INVALID, 2/4, 1/4 —
5/12 on the valid rounds (base was 6/20). `small` alone does NOT
reach the T-11/T-30 >=90% bar. The two systematic failures below
recurred on 3/3 valid rounds and are fixed here with bounded,
measured-variant rules (the same discipline as the Phase 7 fix —
a fixed listed set, never fitted noise):

1. U2 wake word: `small` renders "ہے یونیک" as English "He unique"
   (3/3 valid rounds; `base` did it once too, on identical audio)
   and once as Urdu "ہی یونی". The Hey-word slot therefore accepts
   "he" (Hey/He homophone) and "ہی" (final ے confused for ی) before
   a name-like token.
2. U3 alarm: `small` renders "الارم" as "علرم" (ع for ا) on 3/3
   valid rounds, so the alarm trigger never fired and the command
   was silence. "علرم" joins the alarm-token fixes.

What is deliberately NOT fixed here: one-off single-letter
manglings that gain nothing on the strict live bar ("نگا"/"لگات"
for "لگا", "باک" for "بات", "یونی کا کبلہ"/"یونی کا سبات" for the
U1/U4 name+verb — each seen once and, for U4, missing "سے" as well,
so no token fix could route it) — and the alarm hour word itself
("سات" lost or garbled on some live U3 samples under both models).
With these fixes the expected live score is ~3/4 per round; the
>=90% bar still needs clearer audio (Edge TTS on a normal network)
or a real-mic test on the user's laptop — see
master-plan-2-voice-fix-report.md.

Round 2 of the fix (same file, 2026-11-30): the first 5 post-fix
live rounds scored 1/4, 3/4, 3/4, 4/4, 4/4 (15/20 = 75%).
U2 passed 5/5 (the he/ہی fix). U3 was still the weak link (2/5):
its trigger appeared once more as "اللرم" (second ا heard as ل)
and its period twice as "سبھا" (which the period parser did not
recognise, so the alarm asked "صبح یا شام؟" instead of being
created). Both are bounded, observed-variant fixes in the same
discipline: "اللرم" joins _TOKEN_FIXES, and _fix_subh_mangling
(alarm-context only) now also rewrites "سبھا", "صبا", "صب" and
"صبہ" before an hour word. Measured again (small5fix2, same day):
3/4, 2/4, 3/4, 2/4, 3/4 — 13/20 = 65%. The round-2 fixes held
(the سبھا transcript now creates 3/3 times), but fresh syntheses
invented new variants each round ("ینیکہ", "ہی اونیک",
"He, you need", hour lost, "کیلئے" fused, purpose "ت بو   کام"),
so the score wanders 65–75% and the bounded-rule approach has
reached its ceiling — no third iteration; the >=90% bar needs
clearer audio (Edge TTS on a normal network, or a real mic on
his laptop). See master-plan-2-voice-fix-report.md.

The shipped default model is UNCHANGED (`base` — the old test
test_voice.py::test_voice_status_owner_payload pins it; switching
the default to `small` needs that one assertion updated first).
`small` is selected with UNIQUE_AI_WHISPER_MODEL=small, which is
how the live measurement below was run.
"""

from __future__ import annotations

import asyncio
import io
import socket
import struct
import wave

import httpx
import pytest

from voice.alarm import parse_alarm_text
from voice.commands import parse_voice_command
from voice.normalize import normalize_transcript
from voice.stt import WhisperSTT, describe
from voice.wakeword import detect_wake_word, strip_wake_word


# ----------------------------------------------------------------------
# Fix 1 — "علرم" alarm trigger (Whisper `small`, 3/3 valid live rounds)
# ----------------------------------------------------------------------


def test_fix_normalize_alarm_variant():
    assert normalize_transcript("علرم لگا دو") == "الارم لگا دو"
    assert (
        normalize_transcript("علرم لگا دو، صبح سات بجے، کام کے لیے")
        == "الارم لگا دو، صبح سات بجے، کام کے لیے"
    )


def test_fix_small_alarm_trigger_routes_set_alarm():
    """The canonical alarm sentence with `small`'s trigger mangling
    parses complete: hour 7, purpose "کام"."""
    cmd = parse_voice_command("علرم لگا دو، صبح سات بجے، کام کے لیے")
    assert cmd is not None
    assert cmd.action == "set_alarm"
    assert cmd.alarm is not None
    assert cmd.alarm.complete is True
    assert cmd.alarm.hour_24 == 7
    assert cmd.alarm.purpose == "کام"


def test_fix_round2_alarm_trigger_allarm_variant():
    """small5fix R2 U3: the trigger came back as "اللرم" (second ا
    heard as ل) — the alarm was silence, not even a clarification
    question. It normalises to الارم and the sentence parses."""
    assert normalize_transcript("اللرم لگا دو") == "الارم لگا دو"
    cmd = parse_voice_command("اللرم لگا دو صبا ساتھ بجے کام کے لیے")
    assert cmd is not None
    assert cmd.action == "set_alarm"
    assert cmd.alarm is not None
    assert cmd.alarm.complete is True
    assert cmd.alarm.hour_24 == 7
    assert cmd.alarm.purpose == "کام"


def test_fix_round2_subh_variants_parse():
    """small5fix R1+R3 U3 ("سبھا ساتھ بجے") asked "صبح یا شام؟"
    instead of being created; "صبہ"/"صب" are the same class from
    the pre-fix rounds. All resolve to صبح before an hour word
    (alarm-context only) and the alarm is created."""
    for variant in ("سبھا", "صبا", "صبہ", "صب"):
        cmd = parse_voice_command(
            f"علرم لگا دو {variant} ساتھ بجے کام کے لیے"
        )
        assert cmd is not None, variant
        assert cmd.action == "set_alarm", variant
        assert cmd.alarm is not None, variant
        assert cmd.alarm.complete is True, variant
        assert cmd.alarm.hour_24 == 7, variant
        assert cmd.alarm.purpose == "کام", variant


def test_fix_small_alarm_trigger_graceful_without_hour():
    """Round 1's live transcript ("علرم لگا دو صب بجے کام کے لیے" —
    the hour word lost entirely) must now reach the alarm parser and
    come back as a clarification question, never silence."""
    cmd = parse_voice_command("علرم لگا دو صب بجے کام کے لیے")
    assert cmd is not None
    assert cmd.action == "set_alarm"
    assert cmd.alarm is not None
    assert cmd.alarm.complete is False
    assert "time" in cmd.alarm.missing
    assert "کس وقت" in (cmd.alarm.question or "")


# ----------------------------------------------------------------------
# Fix 2 — "He unique" / "ہی یونی" wake word (Whisper `small`, 3/3)
# ----------------------------------------------------------------------


def test_fix_wake_word_he_unique_wakes():
    """`small` hears "ہے یونیک" as English "He unique" — the Hey/He
    homophone. Same shape as the existing "hey" prefix."""
    assert detect_wake_word("He unique", armed=True) is True
    assert detect_wake_word("He unique.", armed=True) is True
    assert detect_wake_word("He unique") is True
    assert strip_wake_word("He unique") == ""
    assert strip_wake_word("He unique, set an alarm") == "set an alarm"


def test_fix_wake_word_hay_yuni_wakes():
    """`small` also renders the phrase as Urdu "ہی یونی" (final ے
    confused for ی). Same shape as the existing "کی" prefix."""
    assert detect_wake_word("ہی یونی", armed=True) is True
    assert strip_wake_word("ہی یونی") == ""


def test_fix_wake_word_he_prefix_guards_hold():
    """The new prefixes never wake on their own or before a
    non-name token — the T-11 guard is unchanged."""
    assert detect_wake_word("he", armed=True) is False
    assert detect_wake_word("he", armed=False) is False
    assert detect_wake_word("he you", armed=True) is False
    assert detect_wake_word("ہی", armed=True) is False
    assert detect_wake_word("ہی کر رہا ہوں", armed=True) is False
    # NOTE: "he unique idea" DOES wake — trailing words after the
    # phrase are allowed by design ("Hey Unique, set an alarm"), the
    # same as the existing "hey" prefix. Not asserted as a guard.


# ----------------------------------------------------------------------
# The `small` leg itself: explicit model wiring + live transcription
# ----------------------------------------------------------------------


def test_fix_stt_explicit_small_model_name():
    stt = WhisperSTT("small")
    assert stt.model_name == "small"
    assert describe("small")["model"] == "small"
    assert describe("small")["provider"] == "faster-whisper"


def _block_network(monkeypatch):
    """Make any network attempt raise — the offline proof (same
    pattern as the Phase 7 file; local copy, this file is new)."""
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")

    def _blocked(*args, **kwargs):
        raise AssertionError("network attempted while offline")

    monkeypatch.setattr(socket, "create_connection", _blocked)
    monkeypatch.setattr(httpx.Client, "get", _blocked)
    monkeypatch.setattr(httpx.AsyncClient, "get", _blocked)
    monkeypatch.setattr(httpx.Client, "post", _blocked)
    monkeypatch.setattr(httpx.AsyncClient, "post", _blocked)


async def _collect_piper(client, persona, text):
    chunks = []
    async for chunk in client.stream_audio(persona, text):
        chunks.append(chunk)
    return b"".join(chunks)


def _wav_to_pcm16_16k(wav_bytes: bytes) -> bytes:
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


def test_fix_whisper_small_transcribes_piper_audio_offline(monkeypatch):
    """The `small` leg really transcribes offline: same sentence and
    >=5-of-9 word bar as the `base` live round-trip test — the bar is
    not lowered. Two attempts only (`small` is ~5x slower than `base`
    on CPU here); skips if the model cannot load."""
    from voice.errors import STTUnavailable
    from voice.piper_tts import PiperTTSClient

    _block_network(monkeypatch)
    piper = PiperTTSClient()
    if not piper.configured:
        pytest.skip("Piper voice models are not cached on disk here")
    sentence = "میرا نام احمد ہے اور میں پاکستان سے ہوں۔"
    expected = {"میرا", "نام", "احمد", "ہے", "اور", "میں", "پاکستان", "سے", "ہوں"}
    stt = WhisperSTT("small")
    result = None
    overlap = 0
    try:
        for _attempt in range(2):
            wav = asyncio.run(_collect_piper(piper, "unique", sentence))
            pcm = _wav_to_pcm16_16k(wav)
            result = stt.transcribe_pcm(pcm)
            overlap = len(expected & set(result.text.split()))
            if overlap >= 5:
                return
        pytest.fail(
            "Whisper `small` offline round-trip never reached 5/9 words "
            f"(last: {result.text!r}, overlap {overlap})"
        )
    except STTUnavailable as exc:
        pytest.skip(f"Whisper `small` model could not load here: {exc}")
