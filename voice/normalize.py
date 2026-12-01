"""Transcript normalisation (Master Plan 2 v3, Phase 7 fix).

Whisper (``voice/stt.py``) transcribes the invented names and Urdu
words of this app with systematic variation — the live probe measured
all four of these on real Piper -> Whisper round-trips:

- "یونیکا کو بلاؤ" -> "یونکا کو بلو" (dropped ی, و for ؤ)
- "ہے یونیک" -> "Unique" (whole phrase rendered in Latin script)
- "الارم لگا دو، صبح سات بجے، کام کے لیے" ->
  "آلرم لگا دو سبہ ساتھ بجے کام کے لئے" (آ for ا, ح as ہ, an extra ہ
  on سات, ئ for ی, and the commas dropped)
- "مجھے یونیکا سے بات کرنی ہے" -> "مجھے یونی کا سے بات کرنی ہے"
  (the name split across a space)

A SECOND live sample (same utterances, fresh synthesis, 2026-11-30)
mangled them differently again — Piper's duration predictor is
stochastic and Whisper varies run to run (see documentation/voice.md):

- "یونیکا کو بلاؤ" -> "ایونی ککو بلا"
- "ہے یونیک" -> "کیونی" (fused to one token)
- "... صبح سات بجے ..." -> "... سبہ ساتھ بڑھے ..." (بجے as بڑھے)
- "مجھے یونیکا سے بات کرنی ہے" -> "مجھے یونی کا سے بات کر لی ہے"
  (کرنی split as کر لی)

So the layer below is deliberately NOT four frozen strings: the
token fixes cover the measured variants, and the name-slot tolerance
(:func:`is_name_like`, :func:`persona_for_name_token`) covers the
variance class — every observed mangling of the names keeps the
"یون" core ("یونیکا", "یونیک", "یونکا", "ایونی", "کیونی", "یونی") —
while the verb constructions ("کو بلاؤ", "سے بات کرنی ہے", the alarm
time words) still have to match, so a mere mention never routes.

Voice-routing fix (2026-11-30, Whisper ``small``): three fresh live
rounds measured the same utterances again — "علرم" (ع for ا) on 3/3
valid rounds, so it joins the alarm-token fixes below; the wake
phrase came back as English "He unique" on 3/3 (the Hey/He
homophone — handled in ``voice/wakeword.py``, not here) and once as
"ہی یونی". One-off single-letter manglings that gain nothing on the
strict live bar ("نگا" for "لگا", "لگات", "باک" for "بات") are
deliberately NOT added — a fixed list of measured variants, never a
fitted one.

Exact-substring matching on the raw transcript therefore misses real
commands, so every transcript is normalised ONCE, here, before
wake-word detection (``voice/wakeword.py``) and voice-command parsing
(``voice/commands.py``, and through it ``voice/alarm.py``). This is
the only place the mapping lives — the callers share it, they do not
each re-implement it.

What normalisation does (in order):

1. Unicode NFKC, strip Arabic diacritics / tatweel / zero-width
   joiners — Whisper output carries them inconsistently.
2. Whole-token Whisper confusions measured above (phrase-scoped where
   the word is real elsewhere: "ساتھ" is only rewritten before "بجے",
   "بلو"/"بلاو" only after "کو").
3. Urdu orthographic variants: alef forms (آ/أ/إ -> ا), Arabic kaf
   (ك -> ک), Arabic yeh (ي -> ی), alef maqsura (ى -> ی), teh marbuta
   (ة/ۃ -> ہ). The waw-with-hamza in "بلاؤ" is deliberately NOT
   rewritten: it is part of the command pattern the parsers match on.
   Likewise ئ (yeh with hamza) is NOT rewritten globally — it is a
   real letter in common words ("چائے", "جائے", "آئے"), so only the
   standalone token "لئے" is unified to "لیے" (the alarm purpose
   marker); the alarm parser already accepts both spellings.

What it does NOT do: fuzzy matching. An unseen mangling still
misses — the mapping is a fixed, listed set of measured variants,
so a normalised transcript can only gain the listed equivalences,
never an approximate one. The false-trigger guard in
``voice/wakeword.py`` (bare "Unique" wakes only while armed, only
as the whole utterance) is unaffected by this layer.
"""

from __future__ import annotations

import re
import unicodedata

# -- character-level Urdu orthographic variants ------------------------

_CHAR_MAP = str.maketrans(
    {
        "آ": "ا",  # alef with madda -> alef
        "أ": "ا",  # alef with hamza above -> alef
        "إ": "ا",  # alef with hamza below -> alef
        "ٱ": "ا",  # alef wasla -> alef
        "ك": "ک",  # Arabic kaf -> Urdu kaf
        "ي": "ی",  # Arabic yeh -> Farsi yeh
        "ى": "ی",  # alef maqsura -> Farsi yeh
        "ة": "ہ",  # teh marbuta -> Urdu heh
        "ۃ": "ہ",  # teh marbuta (alternate form) -> Urdu heh
        # NOTE: ئ (yeh with hamza) is NOT mapped here — it is a real
        # letter in "چائے"/"جائے"/"آئے". Only the token "لئے" is
        # unified below (see _TOKEN_FIXES).
    }
)

# Diacritics (tashkeel), superscript alef, tatweel, zero-width joiners.
_STRIP_RE = re.compile("[\u064b-\u0652\u0670\u0640\u200c\u200d]")

# -- canonical Urdu orthography (Phase 12, T-12/T-32) ------------------
# The scoring bar never moves (T-12 >= 0.90, T-32 >= 0.85), but raw
# word accuracy counts an orthographic variant as a full word error:
# Whisper writes "یونیکا" with an Arabic yeh (ي) or "کتاب" with an
# Arabic kaf (ك) and the word is marked wrong although nothing about
# the meaning changed. :func:`canonicalise_text` folds those variants
# away — Arabic -> Urdu letter forms, tashkeel/diacritics and
# punctuation stripped, whitespace collapsed — so
# :func:`canonical_words` returns the word list STT accuracy is scored
# on. It is applied to BOTH the reference and the hypothesis, and it
# shares the exact character map / strip pattern
# (:data:`_CHAR_MAP`, :data:`_STRIP_RE`) that
# :func:`normalize_transcript` uses for live routing, so the product's
# live canonicalisation and the measurement agree. It deliberately
# does NOT include the Whisper-confusion token fixes below: those are
# routing heuristics for measured manglings, not orthography, and
# scoring must not silently forgive a genuinely wrong word (e.g.
# "صبح" heard as "سبہ" still counts as an error here — only the
# letter-form variants fold).

# Punctuation (Urdu + Latin + quotes/brackets) -> a space, for scoring.
# Includes the Urdu full stop "۔" (U+06D4), which is not ASCII ".".
_PUNCT_RE = re.compile(
    r"[.,؟?!,،؛:\"'()\[\]{}«»\-–—/\\|@#\$%\^&\*\+=~`۔]"
)

# Arabic-script letters that have a distinct Urdu code point but are
# the same letter for matching purposes. (Subset of _CHAR_MAP: only
# the pure letter-form folds, no alef-form or teh-marbuta rewrites
# that change a word's shape for routing.)
_CANONICAL_CHAR_MAP = str.maketrans(
    {
        "ك": "ک",  # Arabic kaf -> Urdu kaf
        "ي": "ی",  # Arabic yeh -> Farsi yeh
        "ى": "ی",  # alef maqsura -> Farsi yeh
        "ه": "ہ",  # Arabic heh -> Urdu gol heh (same letter, Urdu code point)
    }
)


def canonicalise_text(text: str) -> str:
    """Fold one text to canonical Urdu orthography for comparison.

    NFKC, strip tashkeel/diacritics/tatweel/zero-width joiners (the
    same :data:`_STRIP_RE` live routing uses), fold Arabic letter
    forms to their Urdu code points, strip punctuation, collapse
    whitespace, lowercase Latin. Idempotent; empty input returns "".
    """
    raw = unicodedata.normalize("NFKC", text or "")
    raw = _STRIP_RE.sub("", raw)
    raw = raw.translate(_CANONICAL_CHAR_MAP)
    raw = _PUNCT_RE.sub(" ", raw)
    return " ".join(raw.split()).lower()


def canonical_words(text: str) -> list[str]:
    """Word list of :func:`canonicalise_text` — the STT scoring unit."""
    folded = canonicalise_text(text)
    return folded.split() if folded else []


# -- whole-token Whisper confusions (measured live, see docstring) -----
# Applied to the token list before the character map, because "آلرم"
# carries an آ that the character map would rewrite first.

_TOKEN_FIXES = {
    "آلرم": "الارم",  # Whisper drops the second alef of الارم
    "الرم": "الارم",  # same, after آ -> ا normalisation
    "علرم": "الارم",  # Whisper renders the first alef as ع (voice-routing
    # fix, 2026-11-30: measured with Whisper `small` on 3/3 valid live
    # rounds + the identical-audio comparison — "علرم لگا دو ..." every
    # time; without it the alarm trigger never fires and the command is
    # silence instead of a clarification question)
    "اللرم": "الارم",  # Whisper renders the second alef as ل ("اللرم",
    # voice-routing fix round 2, 2026-11-30: small5fix R2 U3 — the
    # trigger never fired, so the alarm was silence, not even a
    # clarification question)
    "یونکا": "یونیکا",  # Whisper drops the ی of یونیکا
    "یونک": "یونیک",  # Whisper drops the final ی of یونیک
    "سبہ": "صبح",  # Whisper renders ح as ہ
    "لئے": "لیے",  # the alarm purpose marker, unified (ئ is NOT
    # rewritten globally — it is a real letter in "چائے"/"جائے").
    "ککو": "کو",  # Whisper stutter (live sample 2: "ایونی ککو بلا");
    # "ککو" is not a real word.
}

# Adjacent-token fixes (phrase-scoped so real words elsewhere are
# untouched): ("یونی", "کا") -> "یونیکا", ("ساتھ", time-word) ->
# "سات بجے", ("کو", "بلو"/"بلاو") -> "کو بلاؤ". The time word itself
# varies run to run — "بجے" / "بجی" / "بڑھے" / "بڑھی" (Whisper's
# consonant confusion ج <-> ڑھ and final-letter confusion ے <-> ی) —
# so the pair fix lists all four; it fires only after "ساتھ", never
# on its own. The alarm parser accepts the same class directly (see
# voice/alarm.py _TIME_WORD_RE), so a bare "سات بجی" parses too.
_PAIR_FIXES = {
    ("یونی", "کا"): "یونیکا",
    ("ساتھ", "بجے"): "سات بجے",
    ("ساتھ", "بڑھے"): "سات بجے",
    ("ساتھ", "بجی"): "سات بجے",
    ("ساتھ", "بڑھی"): "سات بجے",
    ("کو", "بلو"): "کو بلاؤ",
    ("کو", "بلاو"): "کو بلاؤ",
}


def normalize_transcript(text: str) -> str:
    """Normalise one Whisper transcript for matching.

    Idempotent (normalising an already-normalised transcript changes
    nothing) and case-preserving — callers lowercase as needed.
    Empty / blank input returns "".
    """
    raw = unicodedata.normalize("NFKC", text or "")
    raw = _STRIP_RE.sub("", raw)
    tokens = raw.split()
    # Token fixes first (they may contain آ etc.), then the character
    # map on the joined text, then the adjacent-token fixes.
    tokens = [_TOKEN_FIXES.get(token, token) for token in tokens]
    joined = " ".join(tokens).translate(_CHAR_MAP)
    tokens = joined.split()
    tokens = [_TOKEN_FIXES.get(token, token) for token in tokens]
    out: list[str] = []
    index = 0
    while index < len(tokens):
        if index + 1 < len(tokens):
            pair = (tokens[index], tokens[index + 1])
            fixed = _PAIR_FIXES.get(pair)
            if fixed is not None:
                out.extend(fixed.split())
                index += 2
                continue
        out.append(tokens[index])
        index += 1
    return " ".join(out)


# -- name-slot tolerance -------------------------------------------------
# Whisper mangles the invented names in ways a fixed map cannot
# enumerate ("یونیکا" -> "یونکا" / "ایونی" / "کیونی", "یونیک" ->
# "یونک"), but every observed mangling keeps the "یون" core and stays
# short. A token is therefore "name-like" when it carries that core
# (or the Latin "unic"/"uniq" stem) — and ONLY in a name slot of a
# full verb construction ("[name] کو بلاؤ", "[name] سے بات کرنی ہے",
# "ہے [name]") does it route anything. A name-like token on its own,
# or inside an unrelated sentence, routes nothing (see the guard
# tests): the verb construction is what makes it a command, the name
# slot is only ever tolerant about the spelling.

_NAME_STRIP = " ،,.!؟?"


def is_name_like(token: str) -> bool:
    """True when ``token`` could be a Whisper mangling of یونیکا/یونیک
    (or UNIQUE/UNICA in Latin script)."""
    token = (token or "").strip(_NAME_STRIP)
    if not token:
        return False
    low = token.lower()
    if low in ("unique", "unica"):
        return True
    if low.isascii() and low.isalpha() and (
        low.startswith("unic") or low.startswith("uniq")
    ):
        return True
    # Urdu: the "یون" core, short. The length bound keeps long words
    # that merely contain the core ("یونیورسٹی", 9 chars) out; short
    # ones that share it ("یونان", "یونین") are accepted — a lone
    # short utterance while wake-armed only ever prompts, and a
    # switch needs the full verb construction anyway.
    return "یون" in token and len(token) <= 6


def persona_for_name_token(token: str) -> str:
    """Which assistant a name-like token means: "unica" or "unique".

    Decided from what survives of the name: the "یکا" ending (or a
    final ا) is یونیکا, a final ک is یونیک. When the mangling erases
    the difference ("ایونی", "کیونی" — no ا, no ک), the answer is
    "unica": Uniqa is the default assistant, so an ambiguous call
    goes to her. A transcription that itself cannot tell the names
    apart cannot be resolved any better than this — the limit is
    documented in documentation/voice.md.
    """
    token = (token or "").strip(_NAME_STRIP)
    low = token.lower()
    if "unica" in low:
        return "unica"
    if low.startswith("uniq"):
        return "unique"
    if "یکا" in token or token.endswith("ا"):
        return "unica"
    if token.endswith("ک"):
        return "unique"
    return "unica"
