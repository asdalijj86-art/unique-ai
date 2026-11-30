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
- :class:`AlarmService` stores alarms in the ``alarms`` table
  (``database/models.py``) and fires them: :meth:`AlarmService.check_and_fire`
  marks every due pending alarm ``fired`` and returns it with its wake
  message. Firing needs NO network — the check is a local database
  read, and the wake message is spoken through the local Piper leg when
  the network is off (see ``voice/offline.py``). The PWA polls the
  check endpoint while the app is open.

HONEST LIMIT (stated in the UI and in ``documentation/voice.md``):
an alarm fires ONLY while the laptop is on and the app is open — there
is no background service that can wake a closed laptop. The polling
loop is the mechanism; a closed app polls nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session as SASession

from database.models import Alarm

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
            tail = re.sub(r"\S+\s+بجے", "", tail).strip(" ،,.!؟?").strip()
            tail = re.sub(r"\S+\s+بج\s+کر\s+\S+\s+منٹ", "", tail).strip(" ،,.!؟?").strip()
            for period in _PERIODS:
                tail = tail.replace(period, "").strip(" ،,.!؟?").strip()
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


def parse_alarm_text(text: str, now: datetime | None = None) -> AlarmParseResult:
    """Parse an alarm request ("الارم لگا دو، صبح سات بجے، کام کے لیے").

    Returns the hour (24h), minute, purpose and anything still missing.
    ``now`` is only used to decide nothing here — the fire time is
    computed by :func:`next_fire_time` — so it is accepted and ignored
    for callers that already hold a clock.
    """
    raw = text or ""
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
        m = re.search(r"(\S+)\s+بج\s+کر\s+(\S+)\s+منٹ", cleaned)
        if m:
            hour = _hour_from_word(m.group(1))
            minute = _hour_from_word(m.group(2))
            if minute is None:
                minute = _MINUTE_WORDS.get(m.group(2), 0)
            if hour is not None and not (0 <= hour <= 23 and 0 <= minute <= 59):
                hour, minute = None, 0
    if hour is None:
        # "سات بجے" / "7 بجے" / "7 o'clock" / bare "7"
        m = re.search(r"(\S+)\s+بجے", cleaned)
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
    """True when the text is an alarm request (trigger phrase present)."""
    lowered = _normalise_digits(text or "").lower()
    return any(trigger in lowered for trigger in _ALARM_TRIGGERS)


# -- storage ---------------------------------------------------------------

class AlarmService:
    """Alarms for one user, on the ``alarms`` table."""

    def __init__(self, db: SASession, user_id: int):
        self.db = db
        self.user_id = user_id

    def create(
        self,
        fire_at: datetime,
        purpose: str,
        persona: str = "",
        source: str = "voice",
    ) -> Alarm:
        """Save an alarm. ``fire_at`` must be timezone-aware (UTC)."""
        if fire_at.tzinfo is None:
            raise ValueError("fire_at must be timezone-aware.")
        if not (purpose or "").strip():
            raise ValueError("purpose must not be empty.")
        if persona not in ("unique", "unica", ""):
            raise ValueError("persona must be 'unique', 'unica' or empty.")
        row = Alarm(
            user_id=self.user_id,
            fire_at=fire_at,
            purpose=purpose.strip(),
            persona=persona,
            status="pending",
            source=source,
        )
        self.db.add(row)
        self.db.commit()
        self.db.refresh(row)
        return row

    def create_from_text(
        self, text: str, persona: str = "", now: datetime | None = None
    ) -> tuple[Alarm | None, AlarmParseResult]:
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

    def list(self, include_done: bool = False) -> list[Alarm]:
        query = (
            self.db.query(Alarm)
            .filter(Alarm.user_id == self.user_id)
            .order_by(Alarm.fire_at.asc())
        )
        if not include_done:
            query = query.filter(Alarm.status == "pending")
        return query.all()

    def get(self, alarm_id: int) -> Alarm | None:
        return (
            self.db.query(Alarm)
            .filter(Alarm.user_id == self.user_id, Alarm.id == alarm_id)
            .first()
        )

    def cancel(self, alarm_id: int) -> Alarm | None:
        row = self.get(alarm_id)
        if row is None or row.status != "pending":
            return None
        row.status = "cancelled"
        self.db.commit()
        return row

    def dismiss(self, alarm_id: int) -> Alarm | None:
        row = self.get(alarm_id)
        if row is None or row.status != "fired":
            return None
        row.status = "dismissed"
        self.db.commit()
        return row

    def due(self, now: datetime | None = None) -> list[Alarm]:
        """Pending alarms whose fire time has arrived (not fired yet)."""
        now = now or datetime.now(timezone.utc)
        return (
            self.db.query(Alarm)
            .filter(
                Alarm.user_id == self.user_id,
                Alarm.status == "pending",
                Alarm.fire_at <= now,
            )
            .order_by(Alarm.fire_at.asc())
            .all()
        )

    def check_and_fire(self, now: datetime | None = None) -> list[Alarm]:
        """Fire every due alarm: mark it ``fired`` (with fired_at) and
        return it. Firing is idempotent — a fired alarm is never
        returned again, so a polling client cannot double-fire it."""
        now = now or datetime.now(timezone.utc)
        fired = self.due(now=now)
        for row in fired:
            row.status = "fired"
            row.fired_at = now
        if fired:
            self.db.commit()
        return fired


def _as_utc(value: datetime | None) -> datetime | None:
    """SQLite stores datetimes naive — a naive value read back is UTC
    (every write here is UTC-aware), so re-attach UTC instead of
    showing a bare wall-clock time."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def alarm_to_dict(row: Alarm, active_persona: str = "") -> dict:
    """API shape for one alarm (fire time in UTC + Muscat, for the UI)."""
    persona = row.persona or active_persona or "unica"
    fire_at = _as_utc(row.fire_at)
    assert fire_at is not None
    local = fire_at.astimezone(ALARM_TZ)
    fired_at = _as_utc(row.fired_at)
    created_at = _as_utc(row.created_at)
    return {
        "id": row.id,
        "fire_at": fire_at.isoformat(),
        "fire_at_local": local.isoformat(),
        "fire_at_display": local.strftime("%H:%M"),
        "purpose": row.purpose,
        "persona": persona,
        "status": row.status,
        "source": row.source,
        "wake_message": wake_message(row.purpose, persona),
        "created_at": created_at.isoformat() if created_at else None,
        "fired_at": fired_at.isoformat() if fired_at else None,
    }
