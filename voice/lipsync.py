"""Lip-sync viseme timeline (Master Plan 2, Phase 13, re-audit item 8).

Builds a deterministic viseme timeline from TTS text so the avatar's
mouth can move in time with the spoken reply. This is a
**grapheme-to-viseme approximation**, not a phoneme-accurate
alignment: there is no forced aligner in the stack, and the audio
itself is produced by an external provider (Edge / Gemini / Piper),
so the timeline is estimated from the text at the requested speech
rate and returned as metadata alongside the audio (see
``voice/service.py::VoiceService.synthesize_with_lipsync``). The
frontend plays the timeline against its own audio clock
(``frontend/lipsync.js``).

Design rules
------------
- Deterministic: the same text + rate always yields the same frames.
- Word-level timing: each word gets a duration from its grapheme
  count and the speech rate; frames inside a word split that
  duration evenly. Timestamps are non-decreasing and every frame
  has ``end_s > start_s``.
- Urdu + English: the script of each word is detected separately, so
  mixed Urdu/English sentences work (Roman Urdu is treated as
  English graphemes).
- Empty / whitespace-only text yields an empty timeline — never an
  error, never a fake frame.
- Unknown characters (digits, punctuation, emoji) produce no frame;
  their word still advances the clock so the timeline stays aligned
  with the spoken words around them.

Viseme set (13 + silence): ``sil PP FF TH DD SS CH KK NN RR AA E I O U``.
"""

from __future__ import annotations

from dataclasses import dataclass

# Base speed: graphemes per second at rate 1.0. Piper/Edge Urdu at
# rate 1.0 measures ~12-15 graphemes/second on short replies; 14 is
# the midpoint. The rate multiplies it (rate 2.0 = twice as fast).
CHARS_PER_SECOND = 14.0
# Silence between words, in seconds at rate 1.0 (scaled by 1/rate).
WORD_GAP_S = 0.05
# Shortest word duration, so a one-letter word still gets a visible frame.
MIN_WORD_S = 0.12

SILENCE = "sil"

VISEMES = frozenset(
    {
        SILENCE,
        "PP",  # p, b, m — lips closed
        "FF",  # f, v — lower lip to teeth
        "TH",  # th — tongue between teeth
        "DD",  # t, d — tongue to alveolar ridge
        "SS",  # s, z — narrow groove
        "CH",  # ch, j, sh — rounded, grooved
        "KK",  # k, g — back of tongue raised
        "NN",  # n, l — tongue tip up
        "RR",  # r — bunched tongue
        "AA",  # open a
        "E",  # e — mid spread
        "I",  # i / ee — wide spread
        "O",  # o — rounded open
        "U",  # u / oo / w — tight rounded
    }
)

# --- Urdu grapheme -> viseme (per character) ---------------------------
# Letters are mapped by place of articulation; short-vowel diacritics
# (U+064B-U+0652, U+0670) are skipped — they are not separate mouth
# shapes. Aspirated "ھ" (do-chashmi he) is skipped the same way: it
# colours the previous consonant, it is not a viseme of its own.

_URDU_VISEME = {
    # vowels / vowel carriers
    "ا": "AA",
    "آ": "AA",
    "أ": "AA",
    "إ": "E",
    "ے": "E",
    "ی": "I",
    "ئ": "I",
    "ې": "I",
    "و": "U",
    "ؤ": "U",
    "ۓ": "E",
    # bilabial
    "ب": "PP",
    "پ": "PP",
    "م": "PP",
    # labiodental
    "ف": "FF",
    # alveolar stops
    "ت": "DD",
    "ٹ": "DD",
    "د": "DD",
    "ڈ": "DD",
    "ط": "DD",
    # sibilants
    "س": "SS",
    "ص": "SS",
    "ث": "SS",
    "ز": "SS",
    "ذ": "SS",
    "ظ": "SS",
    # palatal / postalveolar
    "ش": "CH",
    "ژ": "CH",
    "چ": "CH",
    "ج": "CH",
    # velar / guttural (open-throat sounds read as an open mouth)
    "ک": "KK",
    "گ": "KK",
    "ق": "KK",
    "خ": "KK",
    "غ": "KK",
    "ہ": "AA",
    "ح": "AA",
    "ع": "AA",
    # nasal / lateral
    "ن": "NN",
    "ں": "NN",
    "ل": "NN",
    # rhotic
    "ر": "RR",
    "ڑ": "RR",
}

_URDU_SKIP = set("ھًٌٍَُِّْـٰ") | {"\u064b", "\u064c", "\u064d", "\u064e", "\u064f",
                                   "\u0650", "\u0651", "\u0652", "\u0670", "\u0640"}

# --- English grapheme -> viseme (longest match first) -------------------

_ENGLISH_DIGRAPHS = {
    "ph": "FF",
    "th": "TH",
    "ch": "CH",
    "sh": "CH",
    "ng": "KK",
    "wh": "U",
    "qu": "KK",
}

_ENGLISH_VISEME = {
    "a": "AA",
    "e": "E",
    "i": "I",
    "y": "I",
    "o": "O",
    "u": "U",
    "w": "U",
    "b": "PP",
    "p": "PP",
    "m": "PP",
    "f": "FF",
    "v": "FF",
    "t": "DD",
    "d": "DD",
    "k": "KK",
    "c": "KK",
    "g": "KK",
    "q": "KK",
    "s": "SS",
    "z": "SS",
    "x": "SS",
    "n": "NN",
    "l": "NN",
    "r": "RR",
    "j": "CH",
    "h": "AA",
}


def _is_urdu_char(ch: str) -> bool:
    """True for Arabic-script characters (Urdu + Arabic range)."""
    return "\u0600" <= ch <= "\u06ff" or "\u0750" <= ch <= "\u077f"


def detect_script(word: str) -> str:
    """``"ur"`` when the word contains Arabic-script letters, else ``"en"``."""
    return "ur" if any(_is_urdu_char(ch) for ch in word) else "en"


def graphemes_for_word(word: str) -> list[tuple[str, str]]:
    """``[(grapheme, viseme), ...]`` for one word.

    Skipped characters (diacritics, aspiration marks, digits,
    punctuation) contribute nothing; a word with no mappable
    grapheme yields an empty list.
    """
    if detect_script(word) == "ur":
        out: list[tuple[str, str]] = []
        for ch in word:
            if ch in _URDU_SKIP:
                continue
            viseme = _URDU_VISEME.get(ch)
            if viseme is not None:
                out.append((ch, viseme))
        return out
    lowered = word.lower()
    out = []
    i = 0
    while i < len(lowered):
        pair = lowered[i : i + 2]
        if pair in _ENGLISH_DIGRAPHS:
            out.append((pair, _ENGLISH_DIGRAPHS[pair]))
            i += 2
            continue
        viseme = _ENGLISH_VISEME.get(lowered[i])
        if viseme is not None:
            out.append((lowered[i], viseme))
        i += 1
    return out


@dataclass(frozen=True)
class VisemeFrame:
    """One mouth shape over a time slice of the spoken reply."""

    start_s: float
    end_s: float
    viseme: str
    word: str
    grapheme: str

    def to_dict(self) -> dict:
        return {
            "start_s": self.start_s,
            "end_s": self.end_s,
            "viseme": self.viseme,
            "word": self.word,
            "grapheme": self.grapheme,
        }


def estimate_duration_s(text: str, rate: float = 1.0) -> float:
    """Estimated spoken duration of ``text`` at ``rate`` (seconds).

    Same clock as :func:`build_viseme_timeline`; empty text is 0.
    """
    rate = _checked_rate(rate)
    words = (text or "").split()
    if not words:
        return 0.0
    total = 0.0
    for word in words:
        count = max(1, len(graphemes_for_word(word)))
        total += max(MIN_WORD_S, count / (CHARS_PER_SECOND * rate))
    total += WORD_GAP_S / rate * max(0, len(words) - 1)
    return round(total, 3)


def _checked_rate(rate: float) -> float:
    try:
        rate = float(rate)
    except (TypeError, ValueError) as exc:
        raise ValueError("rate must be a number.") from exc
    if not 0.5 <= rate <= 2.0:
        raise ValueError("rate must be between 0.5 and 2.0.")
    return rate


def build_viseme_timeline(text: str, rate: float = 1.0) -> list[VisemeFrame]:
    """Viseme timeline for ``text`` at speech ``rate``.

    Frames are ordered by time, timestamps are non-decreasing, and
    every frame has ``end_s > start_s``. Empty / whitespace-only
    text returns ``[]``.
    """
    rate = _checked_rate(rate)
    words = (text or "").split()
    frames: list[VisemeFrame] = []
    clock = 0.0
    for index, word in enumerate(words):
        graphemes = graphemes_for_word(word)
        count = max(1, len(graphemes))
        word_s = max(MIN_WORD_S, count / (CHARS_PER_SECOND * rate))
        if graphemes:
            per_frame = word_s / len(graphemes)
            for offset, (grapheme, viseme) in enumerate(graphemes):
                start = round(clock + offset * per_frame, 3)
                end = round(clock + (offset + 1) * per_frame, 3)
                if end <= start:  # rounding guard — never emit a zero frame
                    end = round(start + 0.001, 3)
                frames.append(
                    VisemeFrame(
                        start_s=start,
                        end_s=end,
                        viseme=viseme,
                        word=word,
                        grapheme=grapheme,
                    )
                )
        clock += word_s
        if index < len(words) - 1:
            clock += WORD_GAP_S / rate
    return frames


def timeline_to_jsonable(frames: list[VisemeFrame]) -> list[dict]:
    """JSON-serialisable form of a timeline (for API metadata)."""
    return [frame.to_dict() for frame in frames]


def timeline_duration_s(frames: list[VisemeFrame]) -> float:
    """End time of the last frame, or 0.0 for an empty timeline."""
    return frames[-1].end_s if frames else 0.0
