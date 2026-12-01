"""Phase 13 — Document Studio: PDF render exercised + Office handling.

Re-audit items 62/77: ``render_pdf`` existed in ``studios/documents.py``
(Chromium print-to-PDF) but was never exercised in any test, and no
Word / Excel / PowerPoint handling existed in code at all.

These tests exercise the real paths: a real document rendered to a
real PDF (``%PDF-`` header, non-empty), and a create → extract
round-trip for each of .docx / .xlsx / .pptx (library path and the
stdlib zip+xml fallback path), plus the additive export registry in
``studios/documents.py``.
"""

from __future__ import annotations

import pytest

from studios import documents, office
from studios.common import StudioError


@pytest.fixture(autouse=True)
def _studio_tmp(monkeypatch, tmp_path):
    """Point the studio root at a throwaway dir for every test."""
    monkeypatch.setenv("UNIQUE_AI_STUDIO_DIR", str(tmp_path / "studios"))


def _make_doc():
    return documents.create_document(
        None,
        1,
        "cv",
        "Test CV — Adeel",
        template_id="cv-engineer-navy",
        fields={"name": "Adeel Khan", "title": "Engineer", "email": "adeel@example.com"},
        chapters=[
            {"heading": "Experience", "text": "Built bridges in Muscat"},
            {"heading": "Skills", "text": "Welding and design"},
        ],
    )


# ----------------------------------------------------------------------
# Item 62 — render_pdf actually exercised
# ----------------------------------------------------------------------

def test_render_pdf_real_document():
    """A real document renders to a real PDF: %PDF- header, size > 0."""
    doc = _make_doc()
    html_text = documents._render_html(doc)
    assert "<h1>Test CV" in html_text
    pdf = documents.render_pdf(html_text)
    assert isinstance(pdf, bytes)
    assert pdf[:5] == b"%PDF-"
    assert len(pdf) > 1000


def test_render_pdf_from_stored_html_file(tmp_path):
    """The stored .html file for a document renders to PDF too."""
    doc = _make_doc()
    html_path = documents.document_html_path(None, 1, doc["id"])
    assert html_path.exists()
    pdf = documents.render_pdf(html_path.read_text(encoding="utf-8"))
    assert pdf[:5] == b"%PDF-"
    assert len(pdf) > 1000


# ----------------------------------------------------------------------
# Item 62/77 — .docx round-trip
# ----------------------------------------------------------------------

def test_docx_create_extract_round_trip(tmp_path):
    path = tmp_path / "roundtrip.docx"
    office.create_docx(path, "My Title", ["Alpha paragraph", "Beta paragraph"])
    assert path.exists() and path.stat().st_size > 0
    result = office.extract_docx(path)
    assert result["format"] == "docx"
    assert result["source"] in ("python-docx", "stdlib")
    assert "My Title" in result["text"]
    assert "Alpha paragraph" in result["paragraphs"]
    assert "Beta paragraph" in result["paragraphs"]


def test_docx_stdlib_fallback_round_trip(tmp_path, monkeypatch):
    """With python-docx hidden, the stdlib writer/reader still round-trips."""
    monkeypatch.setattr(office, "_HAS_DOCX", False)
    path = tmp_path / "fallback.docx"
    office.create_docx(path, "Fallback Title", ["Fallback paragraph one"])
    result = office.extract_docx(path)
    assert result["source"] == "stdlib"
    assert "Fallback Title" in result["text"]
    assert "Fallback paragraph one" in result["text"]


# ----------------------------------------------------------------------
# Item 62/77 — .xlsx round-trip
# ----------------------------------------------------------------------

def test_xlsx_create_extract_round_trip(tmp_path):
    path = tmp_path / "roundtrip.xlsx"
    office.create_xlsx(
        path,
        "Budget",
        [["Item", "Cost"], ["Bricks", 120], ["Paint", 45]],
    )
    assert path.exists() and path.stat().st_size > 0
    result = office.extract_xlsx(path)
    assert result["format"] == "xlsx"
    assert result["source"] in ("openpyxl", "stdlib")
    assert "Budget" in result["text"]
    assert "Bricks" in result["text"]
    assert "120" in result["text"]
    assert "Paint" in result["text"]
    assert result["sheets"]["Sheet1"][1] == ["Item", "Cost"]


def test_xlsx_stdlib_fallback_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(office, "_HAS_XLSX", False)
    path = tmp_path / "fallback.xlsx"
    office.create_xlsx(path, "Stock", [["Name", "Qty"], ["Nails", 500]])
    result = office.extract_xlsx(path)
    assert result["source"] == "stdlib"
    assert "Stock" in result["text"]
    assert "Nails" in result["text"]
    assert "500" in result["text"]


# ----------------------------------------------------------------------
# Item 62/77 — .pptx round-trip
# ----------------------------------------------------------------------

def test_pptx_create_extract_round_trip(tmp_path):
    path = tmp_path / "roundtrip.pptx"
    office.create_pptx(
        path,
        "Quarterly Review",
        [
            {"title": "Sales", "bullets": ["Up 12 percent", "New region opened"]},
            {"title": "Next Steps", "bullets": ["Hire two staff"]},
        ],
    )
    assert path.exists() and path.stat().st_size > 0
    result = office.extract_pptx(path)
    assert result["format"] == "pptx"
    assert result["source"] in ("python-pptx", "stdlib")
    assert "Quarterly Review" in result["text"]
    assert "Sales" in result["text"]
    assert "Up 12 percent" in result["text"]
    assert "Hire two staff" in result["text"]
    assert len(result["slides"]) == 3  # title slide + 2 content slides


def test_pptx_stdlib_fallback_round_trip(tmp_path, monkeypatch):
    """With python-pptx hidden, the stdlib writer/reader still round-trips."""
    monkeypatch.setattr(office, "_HAS_PPTX", False)
    path = tmp_path / "fallback.pptx"
    office.create_pptx(path, "Fallback Deck", [{"title": "Point", "bullets": ["Detail one"]}])
    result = office.extract_pptx(path)
    assert result["source"] == "stdlib"
    assert "Fallback Deck" in result["text"]
    assert "Detail one" in result["text"]


def test_pptx_stdlib_file_opens_in_python_pptx(tmp_path, monkeypatch):
    """The stdlib-written .pptx must also open in the real library."""
    pytest.importorskip("pptx")
    monkeypatch.setattr(office, "_HAS_PPTX", False)
    path = tmp_path / "stdlib-deck.pptx"
    office.create_pptx(path, "Compat Deck", [{"title": "Slide A", "bullets": ["Bullet A"]}])
    from pptx import Presentation

    prs = Presentation(str(path))
    assert len(prs.slides) == 2
    all_text = "\n".join(
        shape.text for slide in prs.slides for shape in slide.shapes if shape.has_text_frame
    )
    assert "Compat Deck" in all_text
    assert "Bullet A" in all_text


# ----------------------------------------------------------------------
# Document Studio conversion + additive registry in documents.py
# ----------------------------------------------------------------------

@pytest.mark.parametrize("fmt", ["docx", "xlsx", "pptx"])
def test_document_to_office_all_formats(tmp_path, fmt):
    doc = _make_doc()
    path = tmp_path / f"cv.{fmt}"
    office.document_to_office(doc, fmt, path)
    assert path.exists() and path.stat().st_size > 0
    result = office.extract_text(path)
    assert result["format"] == fmt
    assert "Test CV" in result["text"]
    assert "Adeel Khan" in result["text"]
    assert "Built bridges in Muscat" in result["text"]
    assert "Welding and design" in result["text"]


def test_documents_export_registry(tmp_path):
    doc = _make_doc()
    assert documents.supported_document_formats() == ["pdf", "docx", "xlsx", "pptx"]
    for fmt in ("docx", "xlsx", "pptx"):
        path = documents.export_document_office(None, 1, doc["id"], fmt)
        assert path.exists() and path.stat().st_size > 0
        assert path.suffix == f".{fmt}"
        assert office.extract_text(path)["format"] == fmt
    # Files land next to the document's own .json/.html.
    assert (tmp_path / "studios" / "user_1" / "documents" / f"{doc['id']}.json").exists()
    assert (tmp_path / "studios" / "user_1" / "documents" / f"{doc['id']}.docx").exists()


def test_documents_export_rejects_unknown_format(tmp_path):
    doc = _make_doc()
    with pytest.raises(StudioError):
        documents.export_document_office(None, 1, doc["id"], "odt")
    with pytest.raises(StudioError):
        office.create_office(tmp_path / "x.odt", "odt", "T", [])


def test_extract_rejects_unsupported_and_missing(tmp_path):
    txt = tmp_path / "notes.txt"
    txt.write_text("hello", encoding="utf-8")
    with pytest.raises(StudioError):
        office.extract_text(txt)
    with pytest.raises(StudioError):
        office.extract_docx(tmp_path / "nope.docx")
    not_a_docx = tmp_path / "fake.docx"
    not_a_docx.write_text("this is not a zip", encoding="utf-8")
    with pytest.raises(StudioError):
        office.extract_docx(not_a_docx)


def test_office_capabilities_shape():
    caps = office.capabilities()
    assert set(caps) >= {"docx", "xlsx", "pptx"}
    for fmt in ("docx", "xlsx", "pptx"):
        assert "available" in caps[fmt]
        assert caps[fmt]["fallback"] == "stdlib"
