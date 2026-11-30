"""Scripted voice commands (Master Plan 2 v3, Phase 7, T-30 — restored
from v2 §24 item 8: "وائس کمانڈز کام کریں").

A spoken utterance is checked against these patterns BEFORE the Core
Brain sees it (see ``VoiceSession``'s ``command_handler`` hook): a
command executes its action instead of being answered as chat. Anything
that does not match is ordinary conversation and goes to the brain.

Commands (Urdu + English, both assistants):

- ``open_studio`` — "ڈاکومنٹ اسٹوڈیو کھولو" / "open the document
  studio". Targets: document, media, islamic, game, study, map,
  agents, alarms, voice (voice settings), security. All of them are
  LIVE from Phase 8 (v3 §12/§13/§11): ``open_studio_event`` returns
  ``available: True`` and the PWA opens the real screen.
- ``set_alarm`` — "الارم لگا دو، صبح سات بجے، کام کے لیے" (delegates
  to ``voice/alarm.py``; an incomplete request is answered with the
  clarification question, and nothing is saved).
- ``search`` — "تلاش کرو ..." / "search for ..." (NOVA web search).
- ``switch_persona`` — "یونیکا کو بلاؤ" / "switch to UNIQUE" (the
  Phase 4 name-invocation rule, now for voice turns too — see
  ``personalities/invocation.py`` for the text-chat twin).
- ``stop`` — "بس کرو" / "stop" (stop speaking; handled as an
  interruption, not a brain turn).

A command is a whole-utterance match (leading/trailing words allowed);
a name merely mentioned mid-sentence ("Tell UNICA I said hello") is
NOT a command — same rule as text-chat name-invocation.

Normalisation: the raw Whisper transcript is passed through the
shared layer (``voice/normalize.py``) BEFORE any matching, so the
systematic Whisper variants route — "یونکا کو بلو" (for "یونیکا کو
بلاؤ"), "مجھے یونی کا سے بات کرنی ہے" (for "مجھے یونیکا سے بات کرنی
ہے"), "آلرم لگا دو سبہ ساتھ بجے کام کے لئے" (for the canonical alarm
request). The alarm parse itself (``voice/alarm.py``) normalises too,
because the API layer re-parses the raw spoken text when saving.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from voice.alarm import is_alarm_request, parse_alarm_text
from voice.normalize import (
    is_name_like,
    normalize_transcript,
    persona_for_name_token,
)

# Studio / panel targets the PWA knows (all live from Phase 8).
_STUDIO_TARGETS = {
    "document": ("document", "ڈاکومنٹ اسٹوڈیو", "Document Studio"),
    "media": ("media", "میڈیا اسٹوڈیو", "Media Studio"),
    "islamic": ("islamic", "اسلامک اسٹوڈیو", "Islamic Studio"),
    "game": ("game", "گیم اسٹوڈیو", "Game Studio"),
    "study": ("study", "اسٹڈی اسٹوڈیو", "Study Studio"),
    "map": ("map", "نقشہ", "Map"),
    "agents": ("agents", "ایجنٹس", "Agents"),
    "alarms": ("alarms", "الارم", "Alarms"),
    "voice": ("voice", "وائس سیٹنگز", "Voice settings"),
    "security": ("security", "سیکیورٹی", "Security"),
}

_OPEN_WORDS = (
    "کھولو",
    "کھولیں",
    "کھول دو",
    "open",
    "show",
    "دکھاؤ",
    "دکھائیں",
)

_STOP_WORDS = ("بس کرو", "رک جاؤ", "stop speaking", "stop")


@dataclass(frozen=True)
class VoiceCommand:
    """One recognised voice command."""

    action: str  # open_studio | set_alarm | search | switch_persona | stop
    target: str = ""  # studio/panel key, persona name, or search query
    detail: str = ""  # human detail (e.g. alarm purpose, studio label)
    # For set_alarm: the alarm parse (complete or missing details).
    alarm: object = None


def _contains_open_word(text: str) -> bool:
    lowered = text.lower()
    return any(word in lowered for word in _OPEN_WORDS)


def _name_unit_at(tokens: list[str], index: int) -> tuple[int, str] | None:
    """A name in ``tokens`` at ``index``: returns ``(length, persona)``
    or None. Two shapes:

    - a single name-like token (:func:`voice.normalize.is_name_like`)
      — "یونیکا", "یونیک", "یونکا", "ایونی", "کیونی", ...;
    - a two-token SPLIT of the name — "یونی کا" / "یعنی کا" / "یہنی کا"
      (live samples 1-4): a 4-char token of the shape ی?نی followed
      by "کا". Splits are of یونیکا, so they mean "unica". A split
      only counts as a name inside a full call construction (checked
      by the caller) — "یعنی کا مطلب" on its own is not a command.
    """
    if index >= len(tokens):
        return None
    if index + 1 < len(tokens) and tokens[index + 1] == "کا":
        token = tokens[index]
        if (
            len(token) == 4
            and token.startswith("ی")
            and token.endswith("نی")
        ):
            return (2, "unica")
    if is_name_like(tokens[index]):
        return (1, persona_for_name_token(tokens[index]))
    return None


def _fuzzy_switch_command(text: str) -> VoiceCommand | None:
    """Whisper-tolerant switch fallback (live samples 2-4).

    The exact patterns above already cover the canonical phrasings;
    this covers the variance class: a name unit
    (:func:`_name_unit_at` — a name-like token, or a two-token split
    of the name) in a full call construction — "[name] کو بلاؤ"
    (Whisper also renders the verb "بلا", and "کو" doubled as "ککو",
    both normalised first), "[name] سے بات کرنی ہے" (Whisper also
    splits کرنی as "کر لی"), or "مجھے [name] سے بات کرنی ہے". The
    verb construction is required — a name unit on its own or in an
    unrelated sentence ("یونان جانا ہے", "یعنی کا مطلب کیا ہے") is
    NOT a command.
    """
    tokens = [token.strip(" ،,.!؟?") for token in (text or "").split()]
    tokens = [token for token in tokens if token]
    for index, token in enumerate(tokens):
        # "مجھے [name] سے بات کرنی ہے" / "... بات کر لی ہے"
        if token == "مجھے":
            unit = _name_unit_at(tokens, index + 1)
            if unit is not None:
                length, target = unit
                rest = tokens[index + 1 + length :]
                if rest[:4] == ["سے", "بات", "کرنی", "ہے"] or rest[:5] == [
                    "سے",
                    "بات",
                    "کر",
                    "لی",
                    "ہے",
                ]:
                    return VoiceCommand(
                        action="switch_persona", target=target
                    )
        unit = _name_unit_at(tokens, index)
        if unit is None:
            continue
        length, target = unit
        rest = tokens[index + length :]
        # "[name] کو بلاؤ" / "[name] کو بلا"
        if (
            len(rest) >= 2
            and rest[0] == "کو"
            and rest[1] in ("بلاؤ", "بلا")
        ):
            return VoiceCommand(action="switch_persona", target=target)
        # "[name] سے بات کرنی ہے" / "[name] سے بات کر لی ہے"
        if rest[:4] == ["سے", "بات", "کرنی", "ہے"] or rest[:5] == [
            "سے",
            "بات",
            "کر",
            "لی",
            "ہے",
        ]:
            return VoiceCommand(action="switch_persona", target=target)
    return None


def parse_voice_command(text: str) -> VoiceCommand | None:
    """Parse ``text`` into a command, or None (ordinary conversation).

    The transcript is normalised first (shared Whisper layer —
    ``voice/normalize.py``), so systematic transcription variants
    route exactly like the canonical phrasing.
    """
    raw = normalize_transcript(text or "").strip()
    if not raw:
        return None
    lowered = raw.lower()

    # -- stop: "بس کرو" / "stop" (whole utterance, nothing else) ------
    if lowered in _STOP_WORDS or raw in _STOP_WORDS:
        return VoiceCommand(action="stop")

    # -- alarm: trigger phrase present ---------------------------------
    if is_alarm_request(raw):
        parsed = parse_alarm_text(raw)
        return VoiceCommand(
            action="set_alarm",
            target="alarm",
            detail=parsed.purpose,
            alarm=parsed,
        )

    # -- switch persona: name-invocation, voice edition ----------------
    # Switch verbs + a persona name, or the bare Urdu call form.
    for name, latin, urdu in (
        ("unique", "unique", "یونیک"),
        ("unica", "unica", "یونیکا"),
    ):
        switch_patterns = (
            rf"\bswitch to {latin}\b",
            rf"\btalk to {latin}\b",
            rf"\bcall {latin}\b",
            rf"{urdu} کو بلاؤ",
            rf"{urdu} سے بات کرنی ہے",
            rf"مجھے {urdu} سے بات کرنی ہے",
        )
        if any(re.search(p, lowered) for p in switch_patterns):
            return VoiceCommand(action="switch_persona", target=name)
        # Bare name alone ("یونیکا" / "UNIQUE") is a switch request —
        # the Phase 4 text rule, applied to voice.
        if lowered.strip(" ،,.!؟?") in (latin, urdu):
            return VoiceCommand(action="switch_persona", target=name)

    # -- switch persona, Whisper-tolerant fallback ----------------------
    # Live sample 2 ("ایونی ککو بلا", "مجھے یونی کا سے بات کر لی ہے"):
    # the name slot tolerates Whisper's manglings, the verb
    # construction still has to match in full.
    fuzzy = _fuzzy_switch_command(raw)
    if fuzzy is not None:
        return fuzzy

    # -- search: "تلاش کرو X" / "search for X" / "X تلاش کرو" ---------
    m = re.search(r"(?:تلاش کرو|search(?: for)?|ڈھونڈو)\s+(.+)$", raw, re.IGNORECASE)
    if m and m.group(1).strip():
        return VoiceCommand(action="search", target=m.group(1).strip())
    m = re.search(r"^(.+?)\s+تلاش کرو\s*$", raw)
    if m and m.group(1).strip():
        return VoiceCommand(action="search", target=m.group(1).strip())

    # -- open a studio / panel ------------------------------------------
    if _contains_open_word(raw):
        for key, (_slug, urdu_label, latin_label) in _STUDIO_TARGETS.items():
            if urdu_label in raw or latin_label.lower() in lowered or key in lowered:
                return VoiceCommand(
                    action="open_studio", target=key, detail=latin_label
                )

    return None


# -- open_studio event (Master Plan 2 v3, Phase 8) -----------------------
# The WS voice handler in backend/main.py answers an open_studio
# command through this pure function so the flip is unit-testable.
# Phase 8: EVERY target is live (document/media/islamic/game/study
# are real Phase 8 screens; map/agents/alarms/voice/security were
# already live) — ``available`` is True for all of them and the PWA
# opens the real screen. There is no "arrives in Phase 8" path left.

def open_studio_event(command: VoiceCommand) -> dict:
    """``{"reply": ..., "event": {...}}`` for an open_studio command."""
    return {
        "reply": f"Opening {command.detail}.",
        "event": {
            "action": "open_studio",
            "target": command.target,
            "available": True,
        },
    }
