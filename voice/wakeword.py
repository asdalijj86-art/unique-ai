"""Wake-word detection — "Hey Unique" (Master Plan 2 v3, Phase 7, §8).

The wake word is FIXED by the user's ruling (amendments §E decision 3):
**"Hey Unique" for BOTH assistants** — the user picks which assistant
answers once woken. This module is the local-first detection path:

- :func:`detect_wake_word` runs on the locally transcribed text (Whisper
  STT, on-device) — no audio and no transcript ever leaves the machine
  for wake-word detection, and no audio is stored: the utterance PCM is
  discarded as soon as it is transcribed.
- Detection is a contiguous token-sequence match on normalised text, so
  background conversation does not trigger it: "unique idea", "hey you",
  "hey" alone or "unique" alone never match. The phrase must appear as
  the contiguous words ``hey unique`` (Latin) or ``ہے یونیک`` (Urdu
  script, how Whisper usually renders the spoken phrase for an Urdu
  speaker).
- Whisper also renders the phrase as bare Latin ``Unique`` (the "hey"
  dropped entirely — measured live on Piper audio), and a second live
  sample fused it to one token, "کیونی". A third rendering, measured
  with Whisper ``small`` (voice-routing fix, 2026-11-30), is the
  English homophone "He unique" (3/3 valid live rounds, and once with
  ``base`` on identical audio) and the Urdu "ہی یونی" (final ے
  confused for ی). The Hey-word slot therefore accepts "ہے" / "hey" /
  "کی" / "he" / "ہی" before a name-like token — the exposure is a
  background "ہی یونیکا" while wake-armed, which only prompts.
  While the session is wake-armed, a bare single-token name-like
  utterance therefore wakes it too — when armed and listening, a lone
  name-like token is overwhelmingly likely to be the wake word, not a
  remark about something unique. The guard stays real: the bare form
  wakes ONLY while armed AND as the whole utterance — a name-like
  token inside any longer sentence never wakes, armed or not, and
  unarmed a bare name-like token still does nothing (see
  :func:`detect_wake_word`).
  "Name-like" is the shared "یون"-core rule in
  ``voice/normalize.py`` (:func:`is_name_like`).
- Normalisation (``voice/normalize.py``) runs before matching, so
  Whisper's orthographic variation ("یونکا", "آلرم", split names)
  does not break detection.
- The microphone is never opened by this module: listening happens only
  inside an open ``/ws/voice`` session the user started ("Start
  talking"), and the mic-off control stops it — with no socket there is
  no listening at all, and with wake word disabled the session answers
  every utterance normally. See ``VoiceSession`` (``voice/session.py``)
  for the armed/listening states and ``documentation/voice.md``.

Config lives in the preferences table (no new table, no migration):
``voice.wake_word.enabled`` (``"true"``/``"false"``) and
``voice.wake_word.persona`` (``"unique"``/``"unica"`` — which assistant
answers when woken; the default is the active persona at wake time).

Honest limit: this is transcript-level detection, not an on-device
keyword-spotting model — detection accuracy is bounded by STT accuracy
on the phrase, and live-mic accuracy (quiet / noise, T-11 thresholds)
can only be measured on the user's laptop. The tests pin the
detection logic on transcripts, not a claimed live accuracy.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from voice.normalize import is_name_like, normalize_transcript

# The fixed wake word (amendments §E decision 3). One phrase, both
# assistants — never "Hey UNICA", never a per-persona phrase.
WAKE_WORD = "Hey Unique"

# Accepted token sequences after normalisation (see _normalise).
_WAKE_SEQUENCES: tuple[tuple[str, ...], ...] = (
    ("hey", "unique"),
    ("ہے", "یونیک"),
)

# Preference keys (stored via the Phase 2 preferences table).
WAKE_ENABLED_KEY = "voice.wake_word.enabled"
WAKE_PERSONA_KEY = "voice.wake_word.persona"

_PUNCT_RE = re.compile(r"[^\w\s\u0600-\u06ff]", re.UNICODE)


def _normalise(text: str) -> list[str]:
    """Normalise (shared Whisper layer) then lower-case, strip
    punctuation/diacritics, split into tokens."""
    text = unicodedata.normalize("NFKC", normalize_transcript(text or ""))
    text = text.lower()
    # Urdu punctuation lives inside the Arabic block, so the regex
    # below would keep it — strip it explicitly first.
    for punct in ("،", "؛", "؟"):
        text = text.replace(punct, " ")
    text = _PUNCT_RE.sub(" ", text)
    return [token for token in text.split() if token]


def detect_wake_word(text: str, armed: bool = False) -> bool:
    """True when ``text`` contains the wake word as contiguous tokens.

    Leading or trailing words are fine ("Hey Unique, set an alarm"),
    and so is surrounding punctuation — but the phrase itself must be
    contiguous: "hey you, unique idea" does not match, and neither
    does either word alone.

    The name slot is tolerant (``voice/normalize.py``): Whisper
    mangles the name ("یونیک" -> "یونک" / "یونی", "ہے یونیک" fused
    to one token "کیونی"), so "ہے" / "hey" followed by any name-like
    token also wakes, and a bare name-like token wakes when armed.

    ``armed`` is True only while the session is waiting for the wake
    word. When armed, a bare single-token utterance — just "Unique"
    (or "یونیک", or a mangling such as "کیونی") and nothing else —
    also wakes: Whisper drops the "hey" and renders the phrase that
    way (measured live on Piper audio, twice with different
    manglings). The bare form never wakes unarmed, and a name-like
    token inside any longer sentence never wakes, armed or not —
    that is the false-trigger guard, and the T-11
    background-conversation tests pin it.
    """
    tokens = _normalise(text)
    for sequence in _WAKE_SEQUENCES:
        width = len(sequence)
        for start in range(len(tokens) - width + 1):
            if tuple(tokens[start : start + width]) == sequence:
                return True
    # "ہے" / "hey" / "کی" + a mangled name ("ہے کیونی", "کی یونی",
    # "hey uniq"). "کی" is Whisper's rendering of "ہے" (live sample
    # 4). "he" is Whisper's rendering of "Hey" — the Hey/He homophone
    # (voice-routing fix, 2026-11-30: "He unique" on 3/3 valid live
    # rounds with Whisper `small`, and once with `base` on identical
    # audio). "ہی" is Whisper's rendering of "ہے" with the final
    # ے confused for ی (same comparison, `small`: "ہی یونی"). Both
    # only ever run immediately before a name-like token, so "he" /
    # "ہی" alone never wakes; the exposure is a background "ہی یونیکا"
    # while wake-armed, which only prompts (see the T-11 note in
    # documentation/voice.md). The check only ever runs while the
    # session is wake-armed.
    for index in range(len(tokens) - 1):
        if tokens[index] in ("ہے", "hey", "کی", "he", "ہی") and is_name_like(
            tokens[index + 1]
        ):
            return True
    if armed and len(tokens) == 1 and is_name_like(tokens[0]):
        return True
    return False


def strip_wake_word(text: str, armed: bool = False) -> str:
    """Remove the first wake-word occurrence, returning the remainder.

    "Hey Unique, set an alarm" -> "set an alarm"; "Hey Unique" alone
    -> "". The remainder is the actual command/request; an empty
    remainder means the user only said the wake word, and the
    assistant should prompt for what they want instead of answering
    an empty turn. A bare armed name-like token likewise strips to "".
    """
    tokens = _normalise(text)
    for sequence in _WAKE_SEQUENCES:
        width = len(sequence)
        for start in range(len(tokens) - width + 1):
            if tuple(tokens[start : start + width]) == sequence:
                rest = tokens[:start] + tokens[start + width :]
                return " ".join(rest).strip()
    for index in range(len(tokens) - 1):
        if tokens[index] in ("ہے", "hey", "کی", "he", "ہی") and is_name_like(
            tokens[index + 1]
        ):
            rest = tokens[:index] + tokens[index + 2 :]
            return " ".join(rest).strip()
    if armed and len(tokens) == 1 and is_name_like(tokens[0]):
        return ""
    return (text or "").strip()


@dataclass(frozen=True)
class WakeWordConfig:
    """Wake-word settings for one user (from preference rows)."""

    enabled: bool = False
    # Which assistant answers when woken; "" means "the active persona
    # at wake time" (the user's last preference, v3 §3).
    persona: str = ""

    def to_prefs(self) -> dict[str, str]:
        return {
            WAKE_ENABLED_KEY: "true" if self.enabled else "false",
            WAKE_PERSONA_KEY: self.persona,
        }


def load_wake_word_config(prefs: dict[str, str] | None = None) -> WakeWordConfig:
    """Effective wake-word config: stored rows over the defaults
    (disabled; active persona answers). A corrupt row is ignored."""
    prefs = prefs or {}
    raw_enabled = (prefs.get(WAKE_ENABLED_KEY) or "").strip().lower()
    enabled = raw_enabled == "true"
    persona = (prefs.get(WAKE_PERSONA_KEY) or "").strip().lower()
    if persona not in ("unique", "unica"):
        persona = ""
    return WakeWordConfig(enabled=enabled, persona=persona)
