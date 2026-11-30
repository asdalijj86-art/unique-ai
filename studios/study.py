"""Study Studio (v3 §13, T-18) — the complete study system.

Ported BEHAVIOUR from the old React StudyStudio (262 lines) +
``lib/study.ts``: class picker (primary 1–5, middle 6–8, matric 9–10,
inter 11–12, college/university), 14 general subjects, revision plan,
practice/mock questions, exam tracking, assignment/CV handoff to
Document Studio carrying the study context.

NO-LIE RULE (binding, user 2026-11-28 + v3 §13): never invent facts,
formulas or syllabus items.
- An answer comes ONLY from a verified source text: the seeded PCTB
  library store (``library.py`` — currently empty, see its provenance)
  or text the user pasted as the source. The answer quotes the source
  lines and names the citation.
- With no source text the API answers honestly (``answered: false``,
  ``reason: "no_source_text"``) and may offer the old Library TOPICS
  entry ONLY labelled "general guidance — not from the textbook".
- A revision plan is built ONLY from the exam date + topics the user
  names — no syllabus item is ever invented for a class/subject.
- Practice questions are built ONLY from source text the user (or the
  library) supplied — the "answer" is the source line itself.
"""

from __future__ import annotations

import json
import math
import re
from datetime import date, timedelta
from pathlib import Path

from .common import StudioError, StudioNotFound, check_id, iso_now, studio_dir

STUDY_LEVELS = [
    {"id": "primary", "label": "پرائمری (کلاس 1–5)", "classes": [1, 2, 3, 4, 5]},
    {"id": "middle", "label": "مڈل (کلاس 6–8)", "classes": [6, 7, 8]},
    {"id": "matric", "label": "میٹرک (کلاس 9–10)", "classes": [9, 10]},
    {"id": "inter", "label": "انٹر (کلاس 11–12)", "classes": [11, 12]},
    {"id": "college", "label": "کالج / یونیورسٹی", "classes": []},
]

STUDY_SUBJECTS = [
    {"id": "urdu", "label": "Urdu", "urdu": "اردو"},
    {"id": "english", "label": "English", "urdu": "انگریزی"},
    {"id": "maths", "label": "Maths", "urdu": "ریاضی"},
    {"id": "science", "label": "Science", "urdu": "سائنس"},
    {"id": "physics", "label": "Physics", "urdu": "طبیعیات"},
    {"id": "chemistry", "label": "Chemistry", "urdu": "کیمسٹری"},
    {"id": "biology", "label": "Biology", "urdu": "حیاتیات"},
    {"id": "islamiat", "label": "Islamiat", "urdu": "اسلامیات"},
    {"id": "pakistan-studies", "label": "Pakistan Studies", "urdu": "مطالعہ پاکستان"},
    {"id": "computer", "label": "Computer", "urdu": "کمپیوٹر"},
    {"id": "history", "label": "History", "urdu": "تاریخ"},
    {"id": "geography", "label": "Geography", "urdu": "جغرافیہ"},
    {"id": "economics", "label": "Economics", "urdu": "معاشیات"},
    {"id": "art", "label": "Art", "urdu": "آرٹ"},
]


def level_for_class(class_num: int) -> dict | None:
    for level in STUDY_LEVELS:
        if class_num in level["classes"]:
            return level
    return None


def validate_context(level_id=None, class_num=None, subject_id=None) -> dict:
    """Validate a picked class + subject; returns the resolved context."""
    ctx: dict = {}
    if level_id is not None:
        level = next((l for l in STUDY_LEVELS if l["id"] == level_id), None)
        if level is None:
            raise StudioError(f"Unknown level: {level_id!r}.")
        ctx["level_id"] = level_id
    if class_num is not None:
        try:
            class_num = int(class_num)
        except (TypeError, ValueError):
            raise StudioError("class_num must be a number.") from None
        level = level_for_class(class_num)
        if level is None:
            raise StudioError(f"No level covers class {class_num}.")
        ctx["class_num"] = class_num
        ctx["level_id"] = level["id"]
    if subject_id is not None:
        subject = next((s for s in STUDY_SUBJECTS if s["id"] == subject_id), None)
        if subject is None:
            raise StudioError(f"Unknown subject: {subject_id!r}.")
        ctx["subject_id"] = subject_id
    return ctx


# Stopwords are NOT content words: a question that shares only "the /
# what / is" with the source has not matched anything (verifier
# Defect 2 — "What is the speed of light?" vs cell text answered true
# on the shared stopword "the"). _words() drops them, so
# answer_from_source() can only match on a real content word.
STOPWORDS = frozenset(
    """
    the what when where which whose that this these those there here then
    than such about into over under after before between through during
    each other some any all more most only own same too very just also
    been being have has had does did can could will would should may
    might must shall with from your our their his her its you they she
    him them not but and for are was were who how why
    کیا ہیں تھی تھے بھی نہیں لیے ساتھ بعد پہلے اگر ہوں ہونا کرنا کریں
    اپنے اپنی اپنا ہمارا ہمارے تمہارا جنہوں جسے اسے انھیں انکا اسکا
    """.split()
)


def _words(text: str) -> set[str]:
    return {
        w
        for w in re.findall(r"[A-Za-z\u0600-\u06FF]{3,}", (text or "").lower())
        if w not in STOPWORDS
    }


def split_source_lines(source_text: str) -> list[str]:
    """Public alias — the API layer splits pasted source text too."""
    return _split_lines(source_text)


_SENTENCE_END = re.compile(r"(?<=[.!?۔])\s+")


def _split_lines(source_text: str) -> list[str]:
    """Split source text into usable units: lines AND sentences.

    A pasted paragraph ("The cell is ... life. The nucleus controls
    the cell.") is two statements, not one — splitting on newlines
    only (verifier Defect 3) turned it into a single practice
    question. Each sentence (or line without a terminator) of 20+
    characters is one unit; shorter fragments are dropped, as before.
    """
    units = []
    for raw in (source_text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        for part in _SENTENCE_END.split(line):
            part = part.strip()
            if len(part) >= 20:
                units.append(part)
    return units


def answer_from_source(
    question: str, source_lines: list[str], citation: str
) -> dict:
    """Answer ONLY from the given source lines (keyword overlap).

    The answer quotes the matching lines verbatim and names the
    citation. No matching line → honest ``answered: false`` — never
    an invented answer. Matching is on CONTENT words only
    (``_words`` drops stopwords): a question sharing only "the /
    what / is" with the source does not match.
    """
    question = (question or "").strip()
    if not question:
        raise StudioError("question must not be empty.")
    if not source_lines:
        return {
            "answered": False,
            "reason": "no_source_text",
            "message": "No source text is available for this question yet — no answer was invented.",
            "citation": citation,
        }
    q_words = _words(question)
    scored = []
    for line in source_lines:
        overlap = q_words & _words(line)
        if overlap:
            scored.append((len(overlap), line))
    scored.sort(key=lambda item: -item[0])
    if not scored:
        return {
            "answered": False,
            "reason": "no_match_in_source",
            "message": (
                "The source text does not cover this question — "
                "no answer was invented."
            ),
            "citation": citation,
        }
    quotes = [line for _, line in scored[:3]]
    return {
        "answered": True,
        "reason": None,
        "answer": " ".join(quotes),
        "quotes": quotes,
        "citation": citation,
        "note": "Answered only from the source text quoted above.",
    }


def revision_plan(
    exam_month: int, exam_day: int, topics: list[str],
    today: date | None = None,
) -> dict:
    """A day-by-day revision plan from the exam date + the user's own
    topics. NOTHING is invented: every plan item names a topic the user
    gave; with no topics the plan says so instead of inventing any.
    """
    try:
        exam_month = int(exam_month)
        exam_day = int(exam_day)
    except (TypeError, ValueError):
        raise StudioError("exam month and day must be numbers.") from None
    if not (1 <= exam_month <= 12 and 1 <= exam_day <= 31):
        raise StudioError("exam month must be 1–12 and day 1–31.")
    topics = [str(t).strip() for t in (topics or []) if str(t).strip()][:20]
    today = today or date.today()
    year = today.year
    try:
        exam = date(year, exam_month, exam_day)
    except ValueError:
        raise StudioError("That exam date does not exist.") from None
    if exam < today:
        exam = date(year + 1, exam_month, exam_day)
    days_left = (exam - today).days
    if not topics:
        return {
            "exam_date": exam.isoformat(),
            "days_left": days_left,
            "topics": [],
            "plan": [],
            "note": (
                "No topics were given, so no revision topics were listed — "
                "tell me the topics and the plan will cover exactly those."
            ),
        }
    # One topic per day, cycling; the last two days are full revision of
    # the topics already covered (still only the user's topics).
    plan: list[dict] = []
    day = today
    idx = 0
    study_days = max(days_left - 2, 0)
    for _ in range(study_days):
        plan.append(
            {"date": day.isoformat(), "topic": topics[idx % len(topics)], "task": "Revise + practise questions on this topic."}
        )
        day += timedelta(days=1)
        idx += 1
    for _ in range(min(2, days_left)):
        plan.append(
            {"date": day.isoformat(), "topic": "Full revision", "task": "Revise all topics: " + ", ".join(topics) + "."}
        )
        day += timedelta(days=1)
    return {
        "exam_date": exam.isoformat(),
        "days_left": days_left,
        "topics": topics,
        "plan": plan,
        "note": "Built only from the topics you named — no syllabus item was added.",
    }


def practice_from_source(source_text: str, count: int = 5) -> dict:
    """Practice questions built ONLY from the supplied source text.

    Each question asks the student to explain a source statement in
    their own words; the "answer" IS the source line — nothing is
    invented, and with no usable source text the response says so.
    """
    lines = _split_lines(source_text)
    if len(source_text or "") < 50 or not lines:
        return {
            "questions": [],
            "note": "No source text was supplied, so no practice questions were invented. Paste the lesson text to get questions from it.",
        }
    count = max(1, min(int(count or 5), 10))
    questions = []
    for line in lines[:count]:
        questions.append(
            {
                "question": f"Explain this in your own words: “{line[:200]}”",
                "answer_reference": line,
                "source": "from your pasted text",
            }
        )
    return {
        "questions": questions,
        "note": "Every question comes from the source text you supplied; the reference answer is the source line itself.",
    }


# -- exams (stored per user, JSON only — no DB table) ----------------------

def _exams_path(settings, user_id: int) -> Path:
    directory = studio_dir(settings, user_id, "study")
    return directory / "exams.json"


def _load_exams(settings, user_id: int) -> list[dict]:
    path = _exams_path(settings, user_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []
    return data if isinstance(data, list) else []


def _save_exams(settings, user_id: int, exams: list[dict]) -> None:
    path = _exams_path(settings, user_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".exams.json.tmp-{__import__('os').getpid()}"
    tmp.write_text(json.dumps(exams, ensure_ascii=False, indent=2), encoding="utf-8")
    __import__("os").replace(tmp, path)


def list_exams(settings, user_id: int) -> list[dict]:
    return _load_exams(settings, user_id)


def add_exam(settings, user_id: int, label: str, month: int, day: int, subject: str | None = None) -> dict:
    from .common import new_id

    label = (label or "").strip()
    if not label:
        raise StudioError("label must not be empty.")
    try:
        month = int(month)
        day = int(day)
    except (TypeError, ValueError):
        raise StudioError("month and day must be numbers.") from None
    if not (1 <= month <= 12 and 1 <= day <= 31):
        raise StudioError("month must be 1–12 and day 1–31.")
    if subject is not None:
        validate_context(subject_id=subject)
    exam = {
        "id": new_id(),
        "label": label,
        "month": month,
        "day": day,
        "subject": subject,
        "created_at": iso_now(),
    }
    exams = _load_exams(settings, user_id)
    exams.append(exam)
    _save_exams(settings, user_id, exams)
    return exam


def delete_exam(settings, user_id: int, exam_id: str) -> None:
    exam_id = check_id(exam_id)
    exams = _load_exams(settings, user_id)
    if not any(e.get("id") == exam_id for e in exams):
        raise StudioNotFound(f"Unknown exam: {exam_id}.")
    _save_exams(settings, user_id, [e for e in exams if e.get("id") != exam_id])
