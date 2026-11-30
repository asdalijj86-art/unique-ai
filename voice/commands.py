"""Scripted voice commands (Master Plan 2 v3, Phase 7, T-30 — restored
from v2 §24 item 8: "وائس کمانڈز کام کریں").

A spoken utterance is checked against these patterns BEFORE the Core
Brain sees it (see ``VoiceSession``'s ``command_handler`` hook): a
command executes its action instead of being answered as chat. Anything
that does not match is ordinary conversation and goes to the brain.

Commands (Urdu + English, both assistants):

- ``open_studio`` — "ڈاکومنٹ اسٹوڈیو کھولو" / "open the document
  studio". Targets: document, media, islamic, game, study, map,
  agents, alarms, voice (voice settings), security. Studios and Study
  Studio are Phase 8 — the router still returns the action (the PWA
  shows the honest "comes in Phase 8" note instead of faking a
  screen); map/agents/alarms/voice/security open their real panels now.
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
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from voice.alarm import is_alarm_request, parse_alarm_text

# Studio / panel targets the PWA knows (studios are Phase 8 screens).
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


def parse_voice_command(text: str) -> VoiceCommand | None:
    """Parse ``text`` into a command, or None (ordinary conversation)."""
    raw = (text or "").strip()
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
