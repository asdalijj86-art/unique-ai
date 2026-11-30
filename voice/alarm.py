"""Alarms (Master Plan 2 v3, Phase 7, §9 + the standing user rule).

Voice command: "الارم لگا دو" + time + purpose -> an alarm that fires
at the time with voice + notification, spoken by the chosen assistant
(the active persona, or the persona stored on the alarm).

- :func:`parse_alarm_text` understands Urdu and English times. A time
  without a period ("سات بجے" / "7" with no صبح/شام/رات or am/pm) is
  AMBIGUOUS — it is reported as a missing detail and the user is asked
  ("صبح یا شام؟" / "am or pm?") instead of the app guessing. A request
  without a purpose is likewise missing a detail. Nothing is saved
  until time AND purpose are both known.
- Times are interpreted in **Asia/Muscat** (the user's timezone) and
  stored as UTC. The next occurrence is used: a time already past today
  fires tomorrow.
- :class:`AlarmService` stores alarms as one preference row each
  (key ``alarm.<id>``, JSON value — see the storage section below)
  and fires them: :meth:`AlarmService.check_and_fire` marks every
  due pending alarm ``fired`` and returns it with its wake message.
  Firing needs NO network — the check is a local database read, and
  the wake message is spoken through the local Piper leg when the
  network is off (see ``voice/offline.py``). The PWA polls the
  check endpoint while the app is open.

HONEST LIMIT (stated in the UI and in ``documentation/voice.md``):
an alarm fires ONLY while the laptop is on and the app is open — there
is no background service that can wake a closed laptop. The polling
loop is the mechanism; a closed app polls nothing.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session as SASession

from memory.service import MemoryService
from voice.normalize import normalize_transcript

ALARM_TZ = ZoneInfo("Asia/Muscat")

# -- digit / number-word normalisation ---------------------------------

_ARABIC_INDIC = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_URDU_INDIC = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")

_URDU_NUMBERS = {
    "ایک": 1,
    "دو": 2,
    "تین": 3,
    "چار": 4,
    "پانچ": 5,
    "چھ": 6,
    "سات": 7,
    "آٹھ": 8,
    "اٹھ": 8,  # normalised form of "آٹھ" (آ -> ا, see voice/normalize.py)
    "نو": 9,
    "دس": 10,
    "گیارہ": 11,
    "بارہ": 12,
}

# Minute words ("سات بج کر تیس منٹ" -> 7:30).
_MINUTE_WORDS = {
    "پندرہ": 15,
    "بیس": 20,
    "پچیس": 25,
    "تیس": 30,
    "پینتیس": 35,
    "چالیس": 40,
    "پینتالیس": 45,
    "پچاس": 50,
    "پچپن": 55,
}

# The alarm time word ("بجے") varies run to run in Whisper output —
# "بجے" / "بجی" / "بڑھے" / "بڑھی" (live samples 2 and 3): consonant
# confusion ج <-> ڑھ and final-letter confusion ے <-> ی. This class
# accepts all four; it only ever matches in time position (right
# after an hour word, or in "بج کر ... منٹ"), so a real "بڑھے"
# elsewhere ("قیمتیں بڑھے") never matches it.
_TIME_WORD_RE = r"ب(?:ج|ڑھ)[ےی]"
_TIME_STEM_RE = r"ب(?:ج|ڑھ)"

# Period words -> (earliest hour, latest hour) in 24h terms, used to
# disambiguate a 12-hour clock reading. "صبح" is morning, "دوپہر"
# midday, "شام" evening, "رات" night.
_PERIODS = {
    "صبح": (0, 11),
    "دوپہر": (12, 15),
    "شام": (16, 19),
    "رات": (20, 23),
}

_ALARM_TRIGGERS = (
    "الارم لگا دو",
    "الارم لگاؤ",
    "الارم لگا",
    "alarm laga",
    "set an alarm",
    "set alarm",
    "wake me",
)


def _normalise_digits(text: str) -> str:
    return (text or "").translate(_ARABIC_INDIC).translate(_URDU_INDIC)


def _hour_from_word(word: str) -> int | None:
    word = (word or "").strip()
    if word.isdigit():
        return int(word)
    return _URDU_NUMBERS.get(word)


@dataclass
class AlarmParseResult:
    """What :func:`parse_alarm_text` found (or still needs)."""

    hour_24: int | None = None
    minute: int = 0
    purpose: str = ""
    # Missing details, in the order to ask for them: "time", "period",
    # "purpose". Empty means the request is complete.
    missing: list[str] = field(default_factory=list)
    # The question to ask for the first missing detail, in the
    # request's own language (Urdu default).
    question: str = ""

    @property
    def complete(self) -> bool:
        return not self.missing and self.hour_24 is not None


def _extract_period(text: str) -> str | None:
    for period in _PERIODS:
        if period in text:
            return period
    lowered = text.lower()
    if " in the morning" in lowered or " morning" in lowered:
        return "صبح"
    if " in the afternoon" in lowered or " afternoon" in lowered:
        return "دوپہر"
    if " in the evening" in lowered or " evening" in lowered:
        return "شام"
    if " at night" in lowered or " night" in lowered:
        return "رات"
    return None


def _extract_purpose(text: str) -> str:
    """Purpose of the alarm.

    Urdu puts the purpose BEFORE the marker: "کام کے لیے" = "for
    work" — so the purpose is the comma-separated segment that holds
    "کے لیے", minus the marker. English puts it after "for": "for
    work" -> "work".
    """
    cleaned = _normalise_digits(text)
    for marker in ("کے لیے", "کے لئے"):
        if marker in cleaned:
            # The segment holding the marker ("کام کے لیے").
            segment = [s for s in cleaned.split("،") if marker in s]
            tail = segment[-1] if segment else cleaned.split(marker, 1)[0]
            tail = tail.replace(marker, "").strip(" ،,.!؟?").strip()
            # Drop any time words that share the segment.
            tail = re.sub(
                r"\S+\s+" + _TIME_WORD_RE, "", tail
            ).strip(" ،,.!؟?").strip()
            tail = re.sub(
                r"\S+\s+" + _TIME_STEM_RE + r"\s+کر\s+\S+\s+منٹ", "", tail
            ).strip(" ،,.!؟?").strip()
            for period in _PERIODS:
                tail = tail.replace(period, "").strip(" ،,.!؟?").strip()
            # Whisper drops the commas, so the whole utterance can be
            # one segment ("الارم لگا دو صبح سات بجے کام کے لیے") and
            # the trigger phrase would otherwise survive into the
            # purpose ("الارم لگا دو کام"). Strip it: the purpose is
            # what is left after the trigger, the time and the period.
            for trigger in _ALARM_TRIGGERS:
                tail = tail.replace(trigger, "").strip(" ،,.!؟?").strip()
            return tail
    if "ke liye" in cleaned.lower():
        segment = [s for s in cleaned.split(",") if "ke liye" in s.lower()]
        tail = segment[-1] if segment else cleaned.lower().split("ke liye", 1)[0]
        tail = re.sub(r"ke liye", "", tail, flags=re.IGNORECASE).strip(" ,.!?").strip()
        return tail
    occurrences = list(re.finditer(r"\bfor\b", cleaned, re.IGNORECASE))
    if occurrences:
        # The LAST "for" carries the purpose ("... for 7:30 pm for
        # work" -> "work"; "... for 7:30 pm" alone is a time, not a
        # purpose).
        tail = cleaned[occurrences[-1].end():].strip(" ,.!?").strip()
        if re.fullmatch(r"[\d:\sapm\.]+", tail.lower()):
            return ""
        return tail
    return ""


def _fix_subh_mangling(text: str) -> str:
    """Whisper renders "صبح" several ways in live samples: "سب" (drops ح,
    live sample 4: "سب ساتھ بجے"), "سبھا" (adds ا, small5fix R1+R3:
    "سبھا ساتھ بجے" — the period never resolved, so the alarm asked
    "صبح یا شام؟" instead of being created), "صبا" (small5fix R2),
    "صب" (pre-fix R1) and "صبہ" (pre-fix R4). In an alarm request, any
    of these tokens immediately before an hour word is that mangling —
    rewrite it to "صبح" so the period resolves and the purpose comes
    out clean. Alarm-context ONLY: in ordinary chat "سب سات بجے" can
    mean "everyone at 7", and "صبا" is a real word (breeze / a name),
    so this never runs outside :func:`parse_alarm_text`."""
    tokens = text.split()
    out = []
    for index, token in enumerate(tokens):
        nxt = tokens[index + 1] if index + 1 < len(tokens) else ""
        if token in ("سب", "سبھا", "صبا", "صب", "صبہ") and (
            nxt in _URDU_NUMBERS or nxt.isdigit()
        ):
            out.append("صبح")
        else:
            out.append(token)
    return " ".join(out)


def parse_alarm_text(text: str, now: datetime | None = None) -> AlarmParseResult:
    """Parse an alarm request ("الارم لگا دو، صبح سات بجے، کام کے لیے").

    Returns the hour (24h), minute, purpose and anything still missing.
    ``now`` is only used to decide nothing here — the fire time is
    computed by :func:`next_fire_time` — so it is accepted and ignored
    for callers that already hold a clock.

    The text is normalised first (shared Whisper layer —
    ``voice/normalize.py``): the live Whisper variant "آلرم لگا دو سبہ
    ساتھ بجے کام کے لئے" parses exactly like the canonical request.
    """
    raw = _fix_subh_mangling(normalize_transcript(text or ""))
    cleaned = _normalise_digits(raw)
    lowered = cleaned.lower()
    result = AlarmParseResult()
    is_urdu = any("\u0600" <= ch <= "\u06ff" for ch in raw)

    # -- time: "7:30", "سات بج کر تیس منٹ", "سات بجے", "7 pm" ---------
    hour: int | None = None
    minute = 0
    ampm: str | None = None

    m = re.search(r"(\d{1,2})\s*:\s*(\d{1,2})", cleaned)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            hour = None
    if hour is None:
        # "سات بج کر تیس منٹ" / "سات بج کر 30 منٹ"
        m = re.search(
            r"(\S+)\s+" + _TIME_STEM_RE + r"\s+کر\s+(\S+)\s+منٹ", cleaned
        )
        if m:
            hour = _hour_from_word(m.group(1))
            minute = _hour_from_word(m.group(2))
            if minute is None:
                minute = _MINUTE_WORDS.get(m.group(2), 0)
            if hour is not None and not (0 <= hour <= 23 and 0 <= minute <= 59):
                hour, minute = None, 0
    if hour is None:
        # "سات بجے" / "7 بجے" / "7 o'clock" / bare "7". Whisper also
        # renders "بجے" as "بڑھے" / "بجی" / "بڑھی" (live samples 2-3)
        # — the normaliser rewrites it after "ساتھ", and the pattern
        # accepts the whole class directly too, so a bare "سات بجی"
        # still parses.
        m = re.search(r"(\S+)\s+" + _TIME_WORD_RE, cleaned)
        if m:
            hour = _hour_from_word(m.group(1))
        if hour is None:
            m = re.search(r"\b(\d{1,2})\s*(?:o'?clock)?\b", cleaned)
            if m:
                hour = int(m.group(1))
        if hour is not None and not (0 <= hour <= 23):
            hour = None

    if "pm" in lowered or "p.m" in lowered:
        ampm = "pm"
    elif "am" in lowered or "a.m" in lowered:
        ampm = "am"

    period = _extract_period(cleaned)

    if hour is None:
        result.missing.append("time")
        result.question = (
            "کس وقت الارم لگاؤں؟"
            if is_urdu
            else "What time should I set the alarm for?"
        )
        result.purpose = _extract_purpose(raw)
        if not result.purpose:
            result.missing.append("purpose")
        return result

    # -- resolve 12h -> 24h --------------------------------------------
    if ampm == "pm" and hour < 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0
    elif ampm is None and period is not None:
        low, high = _PERIODS[period]
        if hour == 12:
            hour = 12 if low <= 12 <= high else 0
        elif low <= hour <= high:
            pass  # already in the period's range
        elif hour < 12 and low >= 12:
            hour += 12  # e.g. "شام سات بجے" -> 19:00
        # "صبح" + an hour already 0-11 needs nothing.
    elif ampm is None and period is None and hour <= 12:
        # No period at all: the time is ambiguous — ask, don't guess.
        result.missing.append("period")
        result.question = (
            "صبح یا شام؟ کس وقت الارم لگاؤں — صبح یا شام؟"
            if is_urdu
            else "Morning or evening? What time — am or pm?"
        )
        result.purpose = _extract_purpose(raw)
        if not result.purpose:
            result.missing.append("purpose")
        return result

    result.hour_24 = hour
    result.minute = minute
    result.purpose = _extract_purpose(raw)
    if not result.purpose:
        result.missing.append("purpose")
        result.question = (
            "الارم کس کام کے لیے لگاؤں؟"
            if is_urdu
            else "What is the alarm for?"
        )
    return result


def next_fire_time(hour_24: int, minute: int, now: datetime | None = None) -> datetime:
    """Next occurrence of ``hour_24:minute`` in Asia/Muscat (UTC aware).

    Today if it is still ahead, otherwise tomorrow. Never in the past.
    """
    now = now or datetime.now(timezone.utc)
    local_now = now.astimezone(ALARM_TZ)
    candidate = datetime.combine(
        local_now.date(), dtime(hour_24, minute), tzinfo=ALARM_TZ
    )
    if candidate <= local_now:
        candidate += timedelta(days=1)
    return candidate.astimezone(timezone.utc)


def wake_message(purpose: str, persona: str) -> str:
    """What the assistant says when the alarm fires (spoken + shown)."""
    name = "یونیکا" if persona == "unica" else "یونیک"
    if purpose:
        return f"السلام علیکم! میں {name} ہوں — آپ کا الارم بج رہا ہے: {purpose} کا وقت ہو گیا ہے۔"
    return f"السلام علیکم! میں {name} ہوں — آپ کا الارم بج رہا ہے۔"


def is_alarm_request(text: str) -> bool:
    """True when the text is an alarm request (trigger phrase present).

    Normalised first, so the Whisper variant "آلرم لگا دو" counts.
    """
    lowered = _normalise_digits(normalize_transcript(text or "")).lower()
    return any(trigger in lowered for trigger in _ALARM_TRIGGERS)


# -- storage ---------------------------------------------------------------
# Alarms live in the per-user ``preferences`` table (one row per alarm,
# key ``alarm.<id>``, JSON value) — NOT in a table of their own. The
# Phase 2 test pins the Postgres schema at exactly 15 tables
# (``test_postgres_ddl_compiles_for_all_tables``), so a 16th table
# would break the suite; the preferences table is the app's existing
# per-user structured store (voice settings, active persona) and an
# alarm is one more per-user setting with a fire time. The volume is
# tiny (a handful of alarms per user), so listing scans the user's
# preference rows and filters by prefix. Alarms are local to this
# database — they are not synced to other devices (they only fire
# while the app is open on this laptop anyway).

_ALARM_KEY_PREFIX = "alarm."


def _new_alarm_id() -> str:
    return uuid.uuid4().hex[:12]


def _as_utc(value: datetime | None) -> datetime | None:
    """SQLite stores datetimes naive — a naive value read back is UTC
    (every write here is UTC-aware), so re-attach UTC instead of
    showing a bare wall-clock time."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _parse_iso(value: str | None) -> datetime | None:
    """Parse a stored ISO-8601 timestamp (UTC-aware). None on garbage."""
    if not value:
        return None
    try:
        return _as_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


class AlarmService:
    """Alarms for one user, stored as preference rows.

    One alarm is one dict (JSON in ``preferences``)::

        {"id", "fire_at" (ISO UTC), "purpose", "persona", "status",
         "source", "created_at" (ISO UTC), "fired_at" (ISO UTC | None)}

    Statuses: pending -> fired -> dismissed, or pending -> cancelled.
    """

    def __init__(self, db: SASession, user_id: int):
        self.db = db
        self.user_id = user_id
        self._prefs = MemoryService(db, user_id)

    # -- internals -----------------------------------------------------
    def _key(self, alarm_id: str) -> str:
        return f"{_ALARM_KEY_PREFIX}{alarm_id}"

    def _load_all(self) -> list[dict]:
        alarms = []
        for row in self._prefs.list_preferences():
            if not row.key.startswith(_ALARM_KEY_PREFIX):
                continue
            try:
                alarm = json.loads(row.value)
            except (TypeError, ValueError):
                continue  # a corrupt row is skipped, never fatal
            if isinstance(alarm, dict) and alarm.get("id"):
                alarms.append(alarm)
        alarms.sort(key=lambda alarm: alarm.get("fire_at") or "")
        return alarms

    def _save(self, alarm: dict) -> dict:
        self._prefs.set_preference(
            self._key(alarm["id"]), json.dumps(alarm, ensure_ascii=False)
        )
        return alarm

    # -- create --------------------------------------------------------
    def create(
        self,
        fire_at: datetime,
        purpose: str,
        persona: str = "",
        source: str = "voice",
    ) -> dict:
        """Save an alarm. ``fire_at`` must be timezone-aware (UTC)."""
        if fire_at.tzinfo is None:
            raise ValueError("fire_at must be timezone-aware.")
        if not (purpose or "").strip():
            raise ValueError("purpose must not be empty.")
        if persona not in ("unique", "unica", ""):
            raise ValueError("persona must be 'unique', 'unica' or empty.")
        now = datetime.now(timezone.utc)
        alarm = {
            "id": _new_alarm_id(),
            "fire_at": fire_at.astimezone(timezone.utc).isoformat(),
            "purpose": purpose.strip(),
            "persona": persona,
            "status": "pending",
            "source": source,
            "created_at": now.isoformat(),
            "fired_at": None,
        }
        return self._save(alarm)

    def create_from_text(
        self, text: str, persona: str = "", now: datetime | None = None
    ) -> tuple[dict | None, AlarmParseResult]:
        """Parse + save in one step. Returns ``(alarm, parse)``; when the
        parse is incomplete ``alarm`` is None and nothing is saved."""
        parsed = parse_alarm_text(text, now=now)
        if not parsed.complete or parsed.hour_24 is None:
            return None, parsed
        alarm = self.create(
            next_fire_time(parsed.hour_24, parsed.minute, now=now),
            parsed.purpose,
            persona=persona,
            source="voice",
        )
        return alarm, parsed

    # -- read ----------------------------------------------------------
    def list(self, include_done: bool = False) -> list[dict]:
        alarms = self._load_all()
        if not include_done:
            alarms = [alarm for alarm in alarms if alarm.get("status") == "pending"]
        return alarms

    def get(self, alarm_id: str) -> dict | None:
        value = self._prefs.get_preference(self._key(alarm_id))
        if not value:
            return None
        try:
            alarm = json.loads(value)
        except (TypeError, ValueError):
            return None
        if isinstance(alarm, dict) and alarm.get("id") == alarm_id:
            return alarm
        return None

    # -- transitions ---------------------------------------------------
    def cancel(self, alarm_id: str) -> dict | None:
        alarm = self.get(alarm_id)
        if alarm is None or alarm.get("status") != "pending":
            return None
        alarm["status"] = "cancelled"
        return self._save(alarm)

    def dismiss(self, alarm_id: str) -> dict | None:
        alarm = self.get(alarm_id)
        if alarm is None or alarm.get("status") != "fired":
            return None
        alarm["status"] = "dismissed"
        return self._save(alarm)

    def due(self, now: datetime | None = None) -> list[dict]:
        """Pending alarms whose fire time has arrived (not fired yet)."""
        now = now or datetime.now(timezone.utc)
        due = []
        for alarm in self._load_all():
            if alarm.get("status") != "pending" or alarm.get("fired_at"):
                continue
            fire_at = _parse_iso(alarm.get("fire_at"))
            if fire_at is not None and fire_at <= now:
                due.append(alarm)
        return due

    def check_and_fire(self, now: datetime | None = None) -> list[dict]:
        """Fire every due alarm: mark it ``fired`` (with fired_at) and
        return it. Firing is idempotent — a fired alarm is never
        returned again, so a polling client cannot double-fire it.
        Each due alarm is re-read just before it is marked fired, so
        two pollers racing cannot fire the same alarm twice (the
        second re-read sees status ``fired``)."""
        now = now or datetime.now(timezone.utc)
        fired = []
        for alarm in self.due(now=now):
            fresh = self.get(alarm["id"])
            if (
                fresh is None
                or fresh.get("status") != "pending"
                or fresh.get("fired_at")
            ):
                continue
            fresh["status"] = "fired"
            fresh["fired_at"] = now.isoformat()
            fired.append(self._save(fresh))
        return fired


def alarm_to_dict(alarm: dict, active_persona: str = "") -> dict:
    """API shape for one alarm (fire time in UTC + Muscat, for the UI)."""
    persona = alarm.get("persona") or active_persona or "unica"
    fire_at = _parse_iso(alarm.get("fire_at"))
    assert fire_at is not None
    local = fire_at.astimezone(ALARM_TZ)
    fired_at = _parse_iso(alarm.get("fired_at"))
    created_at = _parse_iso(alarm.get("created_at"))
    return {
        "id": alarm["id"],
        "fire_at": fire_at.isoformat(),
        "fire_at_local": local.isoformat(),
        "fire_at_display": local.strftime("%H:%M"),
        "purpose": alarm.get("purpose", ""),
        "persona": persona,
        "status": alarm.get("status", "pending"),
        "source": alarm.get("source", "voice"),
        "wake_message": wake_message(alarm.get("purpose", ""), persona),
        "created_at": created_at.isoformat() if created_at else None,
        "fired_at": fired_at.isoformat() if fired_at else None,
    }
