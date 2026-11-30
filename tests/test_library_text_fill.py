"""Library text fill — Master Plan 2 Phase 8 follow-up (2026-11-30).

The Phase 8 PCTB library source store was EMPTY (all fetched PDFs were
scanned images with no text layer and no OCR in the VM). This file
covers the fill: real text-layer extraction (Route 1) and RapidOCR
(Route 2) seeded into ``studios/data/library_sources.json``.

It does NOT modify any Phase 8 test. Two Phase 8 tests assert the
store is EMPTY and will now fail on purpose — they are stale, not
regressions; see ``master-plan-2-library-fix-report.md`` for the exact
minimal updates they need:
- ``test_library_catalog_and_honest_empty_store`` (seeded_books == [])
- ``test_library_ask_reports_no_source_text_honestly`` (only if
  pctb-9-بیالوجی is seeded; it is MIXED-medium and is held unseeded
  pending a working Urdu OCR route)
"""

from __future__ import annotations

import re

import pytest

from studios import library as studio_library


def _owner_headers(client):
    client.post("/api/auth/register",
                json={"username": "owner", "password": "pw123456"})
    login = client.post("/api/auth/login",
                        json={"username": "owner", "password": "pw123456"})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _seeded_by_id():
    return {b.get("id"): b for b in studio_library.seeded_books()}


def test_library_store_is_seeded_with_provenance():
    """The store is no longer empty: every seeded book carries its
    source URL, extraction method, page scheme, and real page text."""
    store = studio_library.load_sources()
    seeded = store.get("seeded_books") or []
    assert seeded, "the library store must contain seeded books now"
    assert store.get("provenance"), "provenance must be recorded"
    for book in seeded:
        assert book["id"] and book["title"]
        assert book["source_url"].startswith("https://rehmanahmad.com/")
        assert book["method"], "extraction method must be recorded"
        assert book["page_scheme"] == "pdf-index-1-based"
        pages = book["pages"]
        assert pages, f"{book['id']} has no pages"
        numbers = [p["page"] for p in pages]
        assert numbers == sorted(set(numbers)), "page numbers unique + ordered"
        assert all(isinstance(n, int) and n >= 1 for n in numbers)
        assert all(len(str(p["text"]).strip()) >= 20 for p in pages)


def test_library_text_layer_books_are_seeded():
    """Route 1 (pdftotext text layer) books are present with their
    full page counts."""
    seeded = _seeded_by_id()
    for book_id in ("pctb-7-سائنس", "pctb-11-بیالوجی", "pctb-12-کیمسٹری"):
        assert book_id in seeded, f"{book_id} should be seeded from its text layer"
        assert "pdftotext" in seeded[book_id]["method"]
        assert len(seeded[book_id]["pages"]) >= 100


def test_library_catalog_reflects_seeded_books(client):
    owner = _owner_headers(client)
    catalog = client.get("/api/v1/study/library/catalog",
                         headers=owner).json()
    assert catalog["seeded_books"], "catalog must list seeded books"
    assert any(b["id"] == "pctb-7-سائنس" for b in catalog["seeded_books"])
    books = client.get("/api/v1/study/library/books?class_label=7",
                       headers=owner).json()["books"]
    target = [b for b in books if b["id"] == "pctb-7-سائنس"]
    assert target, "class 7 must list pctb-7-سائنس"
    assert target[0]["source_text_available"] is True
    assert target[0]["pages_seeded"] >= 100


def test_library_ask_returns_real_text_with_true_page_citation(client):
    """A real book-text question returns real text, and the citation
    names the pages the quoted text actually comes from — not the
    book's first pages."""
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/study/library/ask",
        headers=owner,
        json={"question": "What is capillary action and transpiration pull?",
              "book_id": "pctb-7-سائنس"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["answered"] is True, data
    assert "capillary" in data["answer"].lower()
    assert "transpiration" in data["answer"].lower()
    citation = data.get("citations") or data.get("citation") or ""
    cited_pages = [int(n) for n in re.findall(r"page (\d+)", str(citation))]
    assert cited_pages, f"citation must name pages: {citation!r}"
    # "capillary" occurs only on pages 17, 18, 19, 20, 25, 30 — none
    # of them is among the book's first kept pages (3, 4, 5), so a
    # citation naming only the first pages would be false.
    assert set(cited_pages) <= {17, 18, 19, 20, 25, 30}, \
        f"citation names pages that do not contain the answer: {citation!r}"
    # Every quoted line must be verbatim text of a cited page.
    seeded = _seeded_by_id()["pctb-7-سائنس"]
    page_text = {p["page"]: p["text"] for p in seeded["pages"]}
    for quote in data.get("quotes", []):
        assert quote in page_text.values(), "quote must be verbatim page text"
        assert any(page_text[n] == quote for n in cited_pages), \
            "cited page must be the page the quote comes from"


def test_library_ask_still_empty_book_answers_honestly(client):
    """A book with genuinely no source text still answers honestly —
    no invented answer, no fake page."""
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/study/library/ask",
        headers=owner,
        json={"question": "What is a cell?",
              "book_id": "pctb-1-جنرل سائنس"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["answered"] is False
    assert data["reason"] == "no_source_text"
    assert "no source text available" in data["message"].lower()


def test_library_ask_ocr_seeded_book_if_present(client):
    """Route 2 (RapidOCR) books answer from their OCRed text when any
    have been merged; skips honestly when none have yet."""
    seeded = _seeded_by_id()
    ocr_books = [b for b in seeded.values()
                 if "rapidocr" in str(b.get("method", "")).lower()]
    if not ocr_books:
        pytest.skip("no RapidOCR-seeded book merged yet")
    book = sorted(ocr_books, key=lambda b: b["id"])[0]
    # Ask about a word that is common in English textbooks; the match
    # is on content words, so the answer must quote real OCRed text.
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/study/library/ask",
        headers=owner,
        json={"question": "What is the definition of this chapter topic?",
              "book_id": book["id"]},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["answered"] is True, data
    assert data.get("quotes"), "an OCR answer must quote real page text"
