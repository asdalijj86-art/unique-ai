"""Document Studio (v3 §12, T-17) — CV + assignment documents.

Ported BEHAVIOUR from the old React DocumentStudio (325 lines):
16 CV templates + 6 assignment templates, live-editable sections, white
paper / black body text (user rule — colour only in headers, accents
and borders). The old client rendered PDF/Word in the browser; this
server port stores the document as a REAL file on disk (JSON + rendered
HTML the user can open, print and save as PDF) — no new dependency, no
fake "PDF generated" claim. Real PDF export also exists now:
``render_pdf()`` renders the stored HTML through Chromium
print-to-PDF (``GET /api/v1/studios/document/{id}/pdf``).

Study handoff (standing video-to-document rule, user 2026-11-15):
- pasted text is copied EXACTLY into the body — only the user's own
  name + ID are swapped in (they live in the header fields);
- a video link is stored AS GIVEN with the honest note that watching it
  needs the live model + internet on the user's laptop — the document
  never claims the video was watched.
"""

from __future__ import annotations

import html
from pathlib import Path

from .common import (
    StudioError,
    StudioNotFound,
    StudioUnavailable,
    check_id,
    find_item,
    iso_now,
    load_index,
    new_id,
    save_index,
    studio_dir,
)

# -- templates (ported 1:1 from the old DocumentStudio constants) --------
CV_TEMPLATES = [
    {"id": "cv-doctor-blue", "name": "Doctor — Royal Blue & White", "kind": "cv", "profession": "Doctors and Medical Professionals", "primary": "#0f2a5c", "secondary": "#eef2ff", "layout": "sidebar"},
    {"id": "cv-doctor-teal", "name": "Medical Professional — Teal", "kind": "cv", "profession": "Doctors and Medical Professionals", "primary": "#0f766e", "secondary": "#ecfdf5", "layout": "top"},
    {"id": "cv-engineer-navy", "name": "Engineer — Navy Blue & Silver", "kind": "cv", "profession": "Engineers", "primary": "#1e3a5f", "secondary": "#e5e7eb", "layout": "sidebar"},
    {"id": "cv-engineer-minimal", "name": "Engineer — Modern Minimal", "kind": "cv", "profession": "Engineers", "primary": "#111827", "secondary": "#f3f4f6", "layout": "minimal"},
    {"id": "cv-teacher-purple", "name": "Teacher — Purple & White", "kind": "cv", "profession": "Teachers and Professors", "primary": "#4c1d95", "secondary": "#f5f3ff", "layout": "top"},
    {"id": "cv-principal-gold", "name": "Principal — Black & Gold", "kind": "cv", "profession": "School Principals", "primary": "#111827", "secondary": "#fef3c7", "layout": "gold"},
    {"id": "cv-manager-corp", "name": "Manager — International Corporate", "kind": "cv", "profession": "Managers and Executives", "primary": "#0f2a5c", "secondary": "#dbeafe", "layout": "top"},
    {"id": "cv-office-green", "name": "Office Employee — Green & White", "kind": "cv", "profession": "Office Employees", "primary": "#14532d", "secondary": "#f0fdf4", "layout": "sidebar"},
    {"id": "cv-it-blue", "name": "IT Professional — Royal Blue", "kind": "cv", "profession": "IT Professionals", "primary": "#1d4ed8", "secondary": "#eff6ff", "layout": "sidebar"},
    {"id": "cv-student", "name": "Student / Fresh Graduate — Elegant Colorful", "kind": "cv", "profession": "Students and Fresh Graduates", "primary": "#be185d", "secondary": "#fdf2f8", "layout": "top"},
    {"id": "cv-business-navy", "name": "Business Professional — Navy & Silver", "kind": "cv", "profession": "Business Professionals", "primary": "#172554", "secondary": "#e2e8f0", "layout": "top"},
    {"id": "cv-medical-premium", "name": "Medical — Academic Premium", "kind": "cv", "profession": "Doctors and Medical Professionals", "primary": "#7c2d12", "secondary": "#fff7ed", "layout": "minimal"},
    {"id": "cv-academic", "name": "Professor — Academic Premium", "kind": "cv", "profession": "Teachers and Professors", "primary": "#334155", "secondary": "#f1f5f9", "layout": "minimal"},
    {"id": "cv-elegant", "name": "All Professions — Elegant Colorful", "kind": "cv", "profession": "All other professions", "primary": "#6d28d9", "secondary": "#ede9fe", "layout": "sidebar"},
    {"id": "cv-minimal", "name": "All Professions — Modern Minimal", "kind": "cv", "profession": "All other professions", "primary": "#000000", "secondary": "#f9fafb", "layout": "minimal"},
    {"id": "cv-executive-gold", "name": "Executive — Black & Gold", "kind": "cv", "profession": "Managers and Executives", "primary": "#111827", "secondary": "#fef9c3", "layout": "gold"},
]
ASG_TEMPLATES = [
    {"id": "asg-school", "name": "School Assignment — Green & White", "kind": "assignment", "profession": "Schools", "primary": "#14532d", "secondary": "#f0fdf4", "layout": "top"},
    {"id": "asg-college", "name": "College Assignment — Royal Blue & White", "kind": "assignment", "profession": "Colleges", "primary": "#0f2a5c", "secondary": "#eef2ff", "layout": "top"},
    {"id": "asg-university", "name": "University Assignment — Purple & White", "kind": "assignment", "profession": "Universities", "primary": "#4c1d95", "secondary": "#f5f3ff", "layout": "top"},
    {"id": "asg-medical", "name": "Medical College — Teal Professional", "kind": "assignment", "profession": "Medical Colleges", "primary": "#0f766e", "secondary": "#ecfdf5", "layout": "top"},
    {"id": "asg-engineering", "name": "Engineering College — Navy & Silver", "kind": "assignment", "profession": "Engineering Colleges", "primary": "#1e3a5f", "secondary": "#e5e7eb", "layout": "top"},
    {"id": "asg-research", "name": "Research Report — Black & Gold Premium", "kind": "assignment", "profession": "Research Projects", "primary": "#111827", "secondary": "#fef3c7", "layout": "gold"},
]
TEMPLATES = CV_TEMPLATES + ASG_TEMPLATES

VIDEO_SOURCE_HONEST_NOTE = (
    "Video source as given (link only): watching this video needs the "
    "live model + internet on the user's laptop. The video was NOT "
    "watched to write this document."
)
TEXT_SOURCE_NOTE = (
    "Pasted text copied exactly into the body — only the student's own "
    "name and ID were swapped in."
)

CV_FIELDS = (
    "name", "title", "email", "phone", "address", "objective",
    "education", "experience", "skills", "languages",
    "certifications", "achievements", "references",
)
ASG_FIELDS = (
    "institution", "student", "roll", "course", "subject", "teacher",
    "date", "title", "references",
)


def template_for(template_id: str | None, kind: str) -> dict:
    if template_id:
        for tpl in TEMPLATES:
            if tpl["id"] == template_id and tpl["kind"] == kind:
                return tpl
    return next(t for t in TEMPLATES if t["kind"] == kind)


def assignment_template_for_level(level_id: str | None) -> str:
    if level_id == "inter":
        return "asg-college"
    if level_id == "college":
        return "asg-university"
    return "asg-school"


def _render_html(doc: dict) -> str:
    """Render the document as printable HTML (white paper, black text)."""
    tpl = doc["template"]
    esc = html.escape
    fields = doc.get("fields", {})
    chapters = doc.get("chapters", [])
    head = "".join(
        f"<p><strong>{esc(k.replace('_', ' ').title())}:</strong> {esc(str(v))}</p>\n"
        for k, v in fields.items()
        if str(v).strip()
    )
    body = "".join(
        f"<h2>{esc(ch.get('heading', ''))}</h2>\n"
        f"<p>{esc(ch.get('text', ''))}</p>\n"
        for ch in chapters
    )
    note = ""
    if doc.get("source_note"):
        note = f"<p class=\"source-note\">{esc(doc['source_note'])}</p>\n"
    return (
        "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        f"<title>{esc(doc['title'])}</title>\n"
        "<style>body{background:#fff;color:#000;font-family:system-ui,sans-serif;"
        "max-width:720px;margin:40px auto;padding:0 24px}h1{border-bottom:3px solid "
        f"{tpl['primary']};padding-bottom:8px}}"
        f"h2{{color:{tpl['primary']}}}.source-note{{background:{tpl['secondary']};"
        "padding:10px;border-radius:8px}}</style>\n</head>\n<body>\n"
        f"<h1>{esc(doc['title'])}</h1>\n{note}{head}{body}</body>\n</html>\n"
    )


def _write_files(directory: Path, doc: dict) -> None:
    (directory / f"{doc['id']}.json").write_text(
        __import__("json").dumps(doc, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (directory / f"{doc['id']}.html").write_text(
        _render_html(doc), encoding="utf-8"
    )


def create_document(
    settings,
    user_id: int,
    kind: str,
    title: str,
    template_id: str | None = None,
    fields: dict | None = None,
    chapters: list[dict] | None = None,
    study_context: dict | None = None,
    source: dict | None = None,
) -> dict:
    """Create a document. ``source`` is the study handoff:
    ``{"kind": "text"|"video", "value": ...}``."""
    if kind not in ("cv", "assignment"):
        raise StudioError("kind must be 'cv' or 'assignment'.")
    title = (title or "").strip()
    if not title:
        raise StudioError("title must not be empty.")
    if len(title) > 200:
        raise StudioError("title is too long (max 200 characters).")
    if study_context and study_context.get("level_id") and kind == "assignment":
        template_id = template_id or assignment_template_for_level(
            study_context["level_id"]
        )
    tpl = template_for(template_id, kind)
    allowed = CV_FIELDS if kind == "cv" else ASG_FIELDS
    clean_fields = {
        k: str(v)[:2000]
        for k, v in (fields or {}).items()
        if k in allowed and str(v).strip()
    }
    clean_chapters = [
        {"heading": str(c.get("heading", ""))[:200], "text": str(c.get("text", ""))[:20000]}
        for c in (chapters or [])
        if str(c.get("heading", "")).strip() or str(c.get("text", "")).strip()
    ]
    source_note = None
    if source and isinstance(source, dict):
        if source.get("kind") == "text" and str(source.get("value", "")).strip():
            # Standing rule: pasted text copied EXACTLY; only name + ID
            # swapped (they live in the header fields above).
            if not clean_chapters:
                clean_chapters = [
                    {"heading": "Introduction", "text": ""},
                    {"heading": "Main Body", "text": str(source["value"])},
                    {"heading": "Conclusion", "text": ""},
                ]
            source_note = TEXT_SOURCE_NOTE
        elif source.get("kind") == "video" and str(source.get("value", "")).strip():
            source_note = VIDEO_SOURCE_HONEST_NOTE + f" Link: {source['value']}"
    if study_context:
        ctx = study_context
        if ctx.get("student_name") and kind == "assignment":
            clean_fields.setdefault("student", str(ctx["student_name"]))
        if ctx.get("roll") and kind == "assignment":
            clean_fields.setdefault("roll", str(ctx["roll"]))
        if ctx.get("topic") and kind == "assignment":
            clean_fields.setdefault("title", str(ctx["topic"]))
        if ctx.get("student_name") and kind == "cv":
            clean_fields.setdefault("name", str(ctx["student_name"]))
    doc = {
        "id": new_id(),
        "kind": kind,
        "title": title,
        "template": tpl,
        "fields": clean_fields,
        "chapters": clean_chapters,
        "study_context": study_context or None,
        "source": source or None,
        "source_note": source_note,
        "created_at": iso_now(),
        "updated_at": iso_now(),
    }
    directory = studio_dir(settings, user_id, "documents")
    items = load_index(directory)
    items.append(
        {
            "id": doc["id"],
            "kind": kind,
            "title": title,
            "template_id": tpl["id"],
            "created_at": doc["created_at"],
            "updated_at": doc["updated_at"],
        }
    )
    _write_files(directory, doc)
    save_index(directory, items)
    return doc


def list_documents(settings, user_id: int) -> list[dict]:
    return load_index(studio_dir(settings, user_id, "documents"))


def get_document(settings, user_id: int, doc_id: str) -> dict:
    doc_id = check_id(doc_id)
    directory = studio_dir(settings, user_id, "documents")
    path = directory / f"{doc_id}.json"
    if not path.exists():
        raise StudioNotFound(f"Unknown document: {doc_id}.")
    import json

    return json.loads(path.read_text(encoding="utf-8"))


def update_document(
    settings, user_id: int, doc_id: str, title=None, fields=None, chapters=None
) -> dict:
    doc = get_document(settings, user_id, doc_id)
    if title is not None:
        title = str(title).strip()
        if not title:
            raise StudioError("title must not be empty.")
        doc["title"] = title
    if fields is not None:
        allowed = CV_FIELDS if doc["kind"] == "cv" else ASG_FIELDS
        doc["fields"].update(
            {
                k: str(v)[:2000]
                for k, v in fields.items()
                if k in allowed and str(v).strip()
            }
        )
    if chapters is not None:
        doc["chapters"] = [
            {"heading": str(c.get("heading", ""))[:200], "text": str(c.get("text", ""))[:20000]}
            for c in chapters
            if str(c.get("heading", "")).strip() or str(c.get("text", "")).strip()
        ]
    doc["updated_at"] = iso_now()
    directory = studio_dir(settings, user_id, "documents")
    _write_files(directory, doc)
    items = load_index(directory)
    entry = find_item(items, doc["id"])
    if entry is not None:
        entry["title"] = doc["title"]
        entry["updated_at"] = doc["updated_at"]
        save_index(directory, items)
    return doc


def delete_document(settings, user_id: int, doc_id: str) -> None:
    doc_id = check_id(doc_id)
    directory = studio_dir(settings, user_id, "documents")
    get_document(settings, user_id, doc_id)  # 404 when unknown
    for suffix in (".json", ".html"):
        path = directory / f"{doc_id}{suffix}"
        if path.exists():
            path.unlink()
    save_index(
        directory,
        [item for item in load_index(directory) if item.get("id") != doc_id],
    )


def render_pdf(html_text: str) -> bytes:
    """Render a document's HTML to a REAL PDF via Chromium print-to-PDF.

    Uses the Playwright Chromium the repo already drives for the agent
    browser workspaces (``browser/manager.py``) — no new dependency.
    Raises :class:`StudioUnavailable` (→ HTTP 502) when Chromium cannot
    run, so a failure is reported honestly instead of a fake PDF.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise StudioUnavailable(
            "PDF export needs Chromium (Playwright), which is not "
            "installed in this environment."
        ) from exc
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page()
            page.set_content(html_text)
            pdf = page.pdf(format="A4", print_background=True)
            browser.close()
            return pdf
    except StudioUnavailable:
        raise
    except Exception as exc:
        raise StudioUnavailable(
            f"PDF export failed in Chromium: {exc}"
        ) from exc


def document_html_path(settings, user_id: int, doc_id: str) -> Path:
    doc = get_document(settings, user_id, doc_id)
    return studio_dir(settings, user_id, "documents") / f"{doc['id']}.html"


# -- Office export (Phase 13, re-audit items 62/77) --------------------
# Additive only: the existing JSON/HTML/PDF behaviour above is untouched.
# Format registry: "pdf" is render_pdf() above; the Office formats are
# handled by studios/office.py (lazy import, so documents.py gains no
# hard dependency on python-docx / openpyxl / python-pptx).

OFFICE_EXPORT_FORMATS = ("docx", "xlsx", "pptx")


def supported_document_formats() -> list[str]:
    """Every export format a document can be rendered to."""
    return ["pdf", *OFFICE_EXPORT_FORMATS]


def export_document_office(settings, user_id: int, doc_id: str, fmt: str) -> Path:
    """Write a document as .docx / .xlsx / .pptx next to its .json/.html.

    Returns the written file path. Raises StudioError for an unknown
    format or document id.
    """
    from .office import _require_format, document_to_office

    fmt = _require_format(fmt)
    doc = get_document(settings, user_id, doc_id)
    directory = studio_dir(settings, user_id, "documents")
    path = directory / f"{doc['id']}.{fmt}"
    return document_to_office(doc, fmt, path)
