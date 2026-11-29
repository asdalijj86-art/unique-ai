"""Name-invocation routing (Master Plan 2 v3, Phase 4, plan §3).

v3 §3: "ڈیفالٹ اسسٹنٹ صارف کی آخری منتخب ترجیح ہوگا۔ دوسرے کو نام
لے کر بلایا جا سکے گا۔" — the default assistant is the user's last
preference; the OTHER assistant is summoned by name.

A message can therefore name a persona. This module decides, from the
message text alone, whether it does — and what kind of naming it is.
It never touches the database and never changes a preference; the chat
path applies the result.

THE RULE (pinned by ``tests/test_phase4_unique_unica.py`` and
``documentation/personas.md``):

- **Switch request** (``kind="switch"``): the user explicitly asks for
  the other assistant — "switch to UNIQUE", "talk to UNICA", "call
  UNIQUE", "یونیکا کو بلاؤ", "مجھے یونیک سے بات کرنی ہے", or just the
  bare name ("UNIQUE", "یونیکا"). The named persona answers AND the
  persisted ``active_persona`` preference is updated, so the named
  persona becomes the new default (last preference).
- **Address** (``kind="address"``): the message STARTS with a persona
  name — "UNIQUE, tell me a story", "UNICA: what is …", "یونیکا،
  سلام" — and is not a switch request. The named persona answers
  THIS TURN ONLY; the persisted default is unchanged.
- **Mention** (no result): the name appears anywhere else, e.g.
  "Tell UNICA I said hello". The active persona answers; nothing
  changes. A name that is not the first word is never treated as an
  address.

Accepted names (v3 §3 / amendments D-4 — standard spellings only):
Latin ``UNIQUE`` / ``UNICA`` (any case) and Urdu-script ``یونیک`` /
``یونیکا``. The old spelling "Uniqa" is NOT accepted — it is not a
standard spelling, and ``persona: "uniqa"`` is rejected everywhere
else too.

A message whose first word is a persona name is read as addressed to
that persona even when the words after it are an ordinary sentence
("Unique ideas for dinner" is answered by UNIQUE for that turn).
That is the documented cost of a first-word rule; it is predictable,
it never changes the stored default, and both personas are equally
capable, so no work is ever lost to it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from personalities.definitions import normalize_persona

# Latin names (case-insensitive) and Urdu-script names. Urdu یونیکا
# starts with یونیک, so the longer form must be tried first.
_LATIN_NAMES = ("unique", "unica")
_URDU_NAMES = ("یونیکا", "یونیک")
_URDU_TO_LATIN = {"یونیکا": "unica", "یونیک": "unique"}

# Punctuation that may follow a name or end a bare summons.
_NAME_TAIL = r"[.!?۔،,:\-—;]*"

# --- Switch requests -------------------------------------------------------
# English: an explicit switch/talk/call verb + name, optionally led by
# "please". The verb must come first (after "please") — "I want to talk
# to UNIQUE" is caught by the "talk to" verb too, because the verb
# phrase is what matters, not the sentence start; the regexes below
# allow a short lead-in for the common phrasings.
_SWITCH_LEAD_EN = (
    r"(?:please\s+)?"
    r"(?:(?:can|could|will|would)\s+you\s+)?"
    r"(?:switch\s+to|talk\s+to|speak\s+to|speak\s+with|call|summon|ask|"
    r"bring|get|connect\s+me\s+to|connect\s+me\s+with|"
    r"i\s+want\s+to\s+talk\s+to|i\s+want\s+to\s+speak\s+to|"
    r"let\s+me\s+talk\s+to|let\s+me\s+speak\s+to|"
    r"i\s+want\s+to\s+speak\s+with|put\s+me\s+through\s+to)\s+"
)
_SWITCH_VERBS_EN = re.compile(
    r"^\s*" + _SWITCH_LEAD_EN + r"(unique|unica)\b",
    re.IGNORECASE,
)
# Urdu: name + a summon verb, or "مجھے <name> سے بات کرنی ہے".
_SWITCH_VERBS_UR = re.compile(
    r"^\s*(?:مجھے\s+)?(یونیکا|یونیک)\s*"
    r"(?:کو\s+بلاؤ|کو\s+بلاو|کو\s+بلائیں|سے\s+بات\s+کرنی\s+ہے|"
    r"سے\s+بات\s+کرو|سے\s+بات\s+کرنی|کو\s+بلا\s+لو)\b",
)
# Bare name (optionally led by "hey" / "اے") and nothing else: a summons.
_BARE_NAME_EN = re.compile(
    r"^\s*(?:hey\s+)?(unique|unica)\s*" + _NAME_TAIL + r"\s*$",
    re.IGNORECASE,
)
_BARE_NAME_UR = re.compile(
    r"^\s*(?:اے\s+)?(یونیکا|یونیک)\s*" + _NAME_TAIL + r"\s*$",
)

# --- Addresses -------------------------------------------------------------
# A name at the very start, optionally led by "hey", followed by
# punctuation and/or words. (A bare name is a switch, caught above.)
_ADDRESS_EN = re.compile(
    r"^\s*(?:hey\s+)?(unique|unica)\b",
    re.IGNORECASE,
)
_ADDRESS_UR = re.compile(r"^\s*(?:اے\s+)?(یونیکا|یونیک)\b")


@dataclass(frozen=True)
class NameInvocation:
    """One detected naming: which persona, and of which kind."""

    persona: str  # "unique" | "unica" (lowercase key)
    kind: str  # "switch" | "address"


def _latin_name(matched: str) -> str:
    return normalize_persona(matched)


def _urdu_name(matched: str) -> str:
    return _URDU_TO_LATIN[matched]


def detect_name_invocation(message: str | None) -> NameInvocation | None:
    """Detect a persona naming in ``message``.

    Returns a :class:`NameInvocation`, or None when the message names
    no persona (no switch request, no leading name). Never raises for
    empty or non-string input.
    """
    if not isinstance(message, str):
        return None
    text = message.strip()
    if not text:
        return None

    # Switch requests first: they are the stronger claim on the message.
    match = _SWITCH_VERBS_EN.match(text)
    if match:
        return NameInvocation(persona=_latin_name(match.group(1)), kind="switch")
    match = _SWITCH_VERBS_UR.match(text)
    if match:
        return NameInvocation(persona=_urdu_name(match.group(1)), kind="switch")
    match = _BARE_NAME_EN.match(text)
    if match:
        return NameInvocation(persona=_latin_name(match.group(1)), kind="switch")
    match = _BARE_NAME_UR.match(text)
    if match:
        return NameInvocation(persona=_urdu_name(match.group(1)), kind="switch")

    # Otherwise a leading name is an address for this turn only.
    match = _ADDRESS_EN.match(text)
    if match:
        return NameInvocation(persona=_latin_name(match.group(1)), kind="address")
    match = _ADDRESS_UR.match(text)
    if match:
        return NameInvocation(persona=_urdu_name(match.group(1)), kind="address")
    return None
