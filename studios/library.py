"""PCTB Library (v3 §13, T-18) — Punjab Textbook Board book catalog +
source-text store.

Two parts, as in the old Library panel:
1. **Book finder** — class (Pre-Primary to 12), medium, subject →
   the official PCTB E-Books portal link + the rehmanahmad.com mirror.
   Unique AI does NOT host or copy the books; the official free PDFs
   stay on the official site. No pirated / paid book is ever offered.
2. **Book Mind** — a question is answered ONLY from the book's seeded
   source text (verbatim page text with a page citation). The old panel's
   TOPICS hand-written answers are kept ONLY as explicitly labelled
   "general guidance — not from the textbook" and are NEVER presented
   as book-text answers.

SOURCE STORE — seeded ONLY from real fetched PCTB PDFs. Fetch attempts
2026-11-30 (this VM), all recorded in ``data/library_sources.json``:
- pctb.punjab.gov.pk/E-Books → HTTP 404; direct /system/files/ PDF
  links from pectaa.edu.pk → HTTP 404. The official host is dead here.
- rehmanahmad.com mirror reachable (200): Class 9 Biology PDF
  (13 MB, 260 pages) and Class 9 Chemistry PDF (56 MB) downloaded —
  both are scanned images; ``pdftotext`` extracts no usable text layer
  (Biology: 0 lines; Chemistry: scattered single letters only) and no
  OCR (tesseract) exists in this VM.
So the shipped store was EMPTY until the 2026-11-30 library fix, which
seeded 23 books (11 from a real PDF text layer, 12 by RapidOCR) with
4,614 pages — see ``scripts/seed_library_text.py`` and
``master-plan-2-library-fix-report.md``. The store file is the place a
real extraction lands when one becomes possible; the Phase 12
background job (``background_jobs.handlers.fill_library_text``) merges
a new book here through :func:`merge_seeded_book`, with the same
validation rules as the seed script. Only verbatim text from a real
fetched PDF may be seeded — never invented, paraphrased, or
hand-written text.
"""

from __future__ import annotations

import json
from pathlib import Path

PCTB_PORTAL_URL = "https://pctb.punjab.gov.pk/E-Books"
MIRROR_BASE_URL = "https://rehmanahmad.com/textbooks/punjab/"
PECTAA_URL = "https://pectaa.edu.pk/books-and-publications/"

CLASSES = ["Pre-Primary", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12"]

SUBJECTS_BY_STAGE = {
    "early": ["اردو", "انگلش", "ریاضی", "جنرل سائنس", "اسلامیات", "معاشرتی علوم"],
    "middle": ["اردو", "انگلش", "ریاضی", "سائنس", "اسلامیات", "معاشرتی علوم", "کمپیوٹر سائنس"],
    "matric": ["اردو", "انگلش", "ریاضی", "فزکس", "کیمسٹری", "بیالوجی", "پاکستان اسٹڈیز", "اسلامیات", "کمپیوٹر سائنس"],
    "inter": ["اردو", "انگلش", "ریاضی", "فزکس", "کیمسٹری", "بیالوجی", "کمپیوٹر سائنس", "اکنامکس", "سٹیٹسٹکس", "سولکس"],
}


def subjects_for_class(class_label: str) -> list[str]:
    try:
        n = int(str(class_label).strip())
    except (TypeError, ValueError):
        return SUBJECTS_BY_STAGE["early"]
    if n <= 5:
        return SUBJECTS_BY_STAGE["early"]
    if n <= 8:
        return SUBJECTS_BY_STAGE["middle"]
    if n <= 10:
        return SUBJECTS_BY_STAGE["matric"]
    return SUBJECTS_BY_STAGE["inter"]


# -- general guidance (the old Library TOPICS index, verbatim) ------------
# NEVER presented as book text. Returned only with the label
# "general guidance — not from the textbook".
TOPICS: dict[str, list[dict]] = {
    "ریاضی": [
        {"chapter": "کسر اور اعشاریہ", "keywords": ["کسر", "fraction", "اعشاریہ", "decimal"], "answer": "کسر کسی پورے کا حصہ ہوتی ہے، جیسے 1/2 یعنی آدھا۔ اعشاریہ بھی وہی حصہ دس کی بنیاد پر لکھتا ہے، جیسے 0.5 یعنی آدھا۔"},
        {"chapter": "جیومیٹری", "keywords": ["جیومیٹری", "geometry", "مثلث", "triangle", "دائرہ", "circle"], "answer": "جیومیٹری شکلوں کی پڑھائی ہے۔ مثلث کے تینوں زاویوں کا مجموعہ 180 درجے ہوتا ہے، اور دائرے کا مرکز سے کنارے تک فاصلہ رداس کہلاتا ہے۔"},
    ],
    "سائنس": [
        {"chapter": "فوٹو سنتھیسز", "keywords": ["فوٹو", "photosynthesis", "پودے", "plant", "کلوروفل"], "answer": "پودے سورج کی روشنی، پانی اور کاربن ڈائی آکسائیڈ سے اپنی خوراک بناتے ہیں، اس عمل کو فوٹو سنتھیسز کہتے ہیں، اور اس میں آکسیجن خارج ہوتی ہے۔"},
        {"chapter": "پانی کا چکر", "keywords": ["پانی", "water cycle", "بخارات", "بارش"], "answer": "پانی کا چکر یہ ہے: سمندر اور زمین سے پانی بخارات بن کر اوپر جاتا ہے، بادل بنتے ہیں، پھر بارش ہو کر پانی واپس زمین پر آ جاتا ہے۔"},
    ],
    "بیالوجی": [
        {"chapter": "خلیہ", "keywords": ["خلیہ", "cell", "نیوکلیس", "nucleus"], "answer": "خلیہ جاندار کی سب سے چھوٹی اکائی ہے۔ نیوکلیس خلیے کا کنٹرول سینٹر ہے، جس میں جینیاتی معلومات ہوتی ہیں۔"},
        {"chapter": "فوٹو سنتھیسز", "keywords": ["فوٹو", "photosynthesis", "پودے"], "answer": "پودوں میں فوٹو سنتھیسز پتوں کے کلوروفل میں ہوتا ہے، جہاں روشنی کی توانائی سے گلوکوز بنتا ہے۔"},
    ],
    "فزکس": [
        {"chapter": "حرکت", "keywords": ["حرکت", "motion", "رفتار", "speed", "velocity"], "answer": "حرکت کا مطلب جگہ بدلنا ہے۔ رفتار = فاصلہ ÷ وقت۔ اگر کوئی چیز برابر وقت میں برابر فاصلہ طے کرے تو اس کی حرکت یکساں کہلاتی ہے۔"},
        {"chapter": "توانائی", "keywords": ["توانائی", "energy", "طاقت"], "answer": "توانائی کام کرنے کی صلاحیت ہے۔ یہ نہ بنتی ہے نہ ختم ہوتی ہے، صرف ایک شکل سے دوسری شکل میں بدلتی ہے۔"},
    ],
    "کیمسٹری": [
        {"chapter": "ایٹم", "keywords": ["ایٹم", "atom", "پروٹان", "الیکٹران"], "answer": "ایٹم مادے کی سب سے چھوٹی اکائی ہے، جس میں پروٹان، نیوٹران اور الیکٹران ہوتے ہیں۔ پروٹان مثبت، الیکٹران منفی چارج رکھتا ہے۔"},
    ],
    "انگلش": [
        {"chapter": "Tenses", "keywords": ["tense", "past", "present", "future", "ٹینس"], "answer": "Tense وقت بتاتا ہے: Present یعنی اب، Past یعنی گزرا ہوا، Future یعنی آنے والا۔ مثال: I go (present)، I went (past)، I will go (future)۔"},
    ],
    "اردو": [
        {"chapter": "اسم اور فعل", "keywords": ["اسم", "فعل", "صفت"], "answer": "اسم کسی شخص، جگہ یا چیز کا نام ہے، فعل کام بتاتا ہے، اور صفت اسم کی خوبی بتاتی ہے۔ مثال: اچھا لڑکا دوڑا — لڑکا اسم، دوڑا فعل، اچھا صفت۔"},
    ],
}


def general_guidance(question: str) -> dict | None:
    """The old TOPICS keyword match — returned ONLY with its honest
    label. Returns None when nothing matches (no invented answer)."""
    q = (question or "").strip().lower()
    if not q:
        return None
    for subject, entries in TOPICS.items():
        for entry in entries:
            if any(kw.lower() in q for kw in entry["keywords"]):
                return {
                    "subject": subject,
                    "chapter": entry["chapter"],
                    "answer": entry["answer"],
                    "label": "general guidance — not from the textbook",
                }
    return None


# -- the source-text store --------------------------------------------------

def _store_path() -> Path:
    return Path(__file__).resolve().parent / "data" / "library_sources.json"


def load_sources() -> dict:
    """The seeded source store (empty until a real PDF extraction lands)."""
    try:
        data = json.loads(_store_path().read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {"seeded_books": [], "provenance": {}}
    return data if isinstance(data, dict) else {"seeded_books": [], "provenance": {}}


def seeded_books() -> list[dict]:
    return load_sources().get("seeded_books") or []


def book_by_id(book_id: str) -> dict | None:
    for book in seeded_books():
        if book.get("id") == book_id:
            return book
    return None


def catalog_books(class_label: str | None = None, subject: str | None = None) -> list[dict]:
    """The catalog: every class/subject combination is a real PCTB book
    entry with its portal link — but ``source_text_available`` is true
    ONLY for books actually seeded from a fetched PDF (none yet)."""
    books: list[dict] = []
    classes = [class_label] if class_label else CLASSES
    seeded = {b.get("id"): b for b in seeded_books()}
    for cls in classes:
        for subj in subjects_for_class(cls):
            if subject and subject not in (subj,):
                continue
            book_id = f"pctb-{cls}-{subj}"
            entry = {
                "id": book_id,
                "class": cls,
                "subject": subj,
                "title": f"PCTB {subj} — Class {cls}",
                "portal_url": PCTB_PORTAL_URL,
                "mirror_url": MIRROR_BASE_URL,
                "source_text_available": book_id in seeded,
                "pages_seeded": len(seeded[book_id].get("pages", [])) if book_id in seeded else 0,
            }
            books.append(entry)
    return books


def ask_from_sources(question: str, book_id: str | None = None) -> dict:
    """Answer ONLY from seeded book page text, with a page citation.

    No seeded text for the book (or no book at all) → honest
    ``answered: false`` with ``reason: "no_source_text"`` — the caller
    may then offer labelled general guidance, never a book answer.
    """
    from .study import answer_from_source

    question = (question or "").strip()
    if not question:
        from .common import StudioError

        raise StudioError("question must not be empty.")
    books = [book_by_id(book_id)] if book_id else seeded_books()
    books = [b for b in books if b]
    if book_id and not books:
        return {
            "answered": False,
            "reason": "no_source_text",
            "message": "No source text available for this book yet — the book's pages have not been seeded from a real PCTB PDF.",
            "book_id": book_id,
        }
    if not books:
        return {
            "answered": False,
            "reason": "no_source_text",
            "message": "No source text available for this book yet — no PCTB book pages have been seeded from a real PDF.",
            "book_id": book_id,
        }
    lines: list[str] = []
    citations: list[str] = []
    line_citation: dict[str, str] = {}
    for book in books:
        for page in book.get("pages", []):
            text = str(page.get("text", "")).strip()
            if text:
                lines.append(text)
                cit = (f"{book.get('title', book.get('id'))}, "
                       f"page {page.get('page')}")
                citations.append(cit)
                # First page wins if the same text repeats.
                line_citation.setdefault(text, cit)
    if not lines:
        return {
            "answered": False,
            "reason": "no_source_text",
            "message": "No source text available for this book yet.",
            "book_id": book_id,
        }
    result = answer_from_source(question, lines, citation="; ".join(citations[:3]))
    if result.get("answered"):
        # Cite the pages the quoted lines actually come from — not the
        # book's first pages. A citation naming the wrong page is a
        # false citation.
        matched: list[str] = []
        for quote in result.get("quotes", []):
            cit = line_citation.get(quote)
            if cit and cit not in matched:
                matched.append(cit)
        if matched:
            result["citation"] = "; ".join(matched)
        result["book_id"] = books[0].get("id")
    else:
        result["book_id"] = books[0].get("id")
    return result


# -- merging a newly filled book (Phase 12 background job) ---------------

def validate_seed(seed: dict) -> list[str]:
    """Validate one book seed — the same rules as
    ``scripts/seed_library_text.py`` (NO-LIE: only verbatim text from
    a real fetched PDF; page numbers are 1-based ints, unique; every
    page carries >= 20 characters of real text). Returns the list of
    errors (empty = valid)."""
    errors: list[str] = []
    if not isinstance(seed, dict):
        return ["seed is not a JSON object"]
    for key in ("id", "title", "source_url", "method", "pages"):
        if key not in seed or seed[key] in (None, ""):
            errors.append(f"missing/empty {key!r}")
    pages = seed.get("pages")
    if not isinstance(pages, list) or not pages:
        errors.append("'pages' must be a non-empty list")
        return errors
    seen: set[int] = set()
    for entry in pages:
        if not isinstance(entry, dict):
            errors.append(f"page entry is not an object: {entry!r}")
            continue
        page, text = entry.get("page"), entry.get("text")
        if not isinstance(page, int) or page < 1:
            errors.append(f"bad page number: {page!r}")
        elif page in seen:
            errors.append(f"duplicate page {page}")
        else:
            seen.add(page)
        if not isinstance(text, str) or not text.strip():
            errors.append(f"empty text on page {page!r}")
        elif len(text.strip()) < 20:
            errors.append(f"suspiciously short text on page {page!r}")
    return errors


def merge_seeded_book(seed: dict, run_note: str = "") -> dict:
    """Upsert one validated book seed into the source-text store.

    The product path for the Phase 12 ``library_ocr_fill`` background
    job (and the only in-product writer of the store). Raises
    ``ValueError`` listing every validation error — an invalid seed
    never touches the store. The write is atomic (temp file +
    replace) and the store's provenance gains one entry per merge,
    exactly as the seed script does.
    """
    errors = validate_seed(seed)
    if errors:
        raise ValueError("invalid seed: " + "; ".join(errors))
    store = load_sources()
    by_id = {b.get("id"): b for b in store.get("seeded_books", [])}
    by_id[seed["id"]] = {
        "id": seed["id"],
        "title": seed["title"],
        "source_url": seed["source_url"],
        "method": seed["method"],
        "page_scheme": seed.get("page_scheme", "pdf-index-1-based"),
        "pages": seed["pages"],
    }
    store["seeded_books"] = [by_id[k] for k in sorted(by_id)]
    total_pages = sum(len(b.get("pages", [])) for b in store["seeded_books"])
    store.setdefault("provenance", {}).setdefault("fill_runs_2026_11_30", []).append({
        "merged_books": [seed["id"]],
        "books_total": len(store["seeded_books"]),
        "pages_total": total_pages,
        "note": run_note or "seed merge via studios/library.py (background job)",
    })
    path = _store_path()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return {
        "id": seed["id"],
        "pages": len(seed["pages"]),
        "books_total": len(store["seeded_books"]),
        "pages_total": total_pages,
    }
