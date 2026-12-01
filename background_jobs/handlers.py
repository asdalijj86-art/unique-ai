"""Background-job handlers (Phase 12, T-29).

A handler is ``callable(payload_dict) -> dict`` — the returned dict
is stored as the job's ``last_result``. A handler that raises ends
the job ``failed`` with the exception recorded (see
``background_jobs.queue.run_job``); it never deletes or drops the job.

Built-in kinds:

- ``"library_ocr_fill"`` — fetch one PCTB book's PDF and store its
  real text layer in the library source store, through the same
  merge path ``studios/library.py`` uses
  (:func:`studios.library.merge_seeded_book`). No OCR engine exists
  in-product: a scanned PDF (no extractable text layer) ends the
  job ``failed`` with that reason recorded, never with invented
  text. The text layer is extracted with the system ``pdftotext``
  binary (present in this environment); when it is missing the job
  fails with the exact reason.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from studios.library import merge_seeded_book

MIN_PAGE_CHARS = 20  # same floor as the seed validation rules


def _fetch_pdf_bytes(source_url: str) -> bytes:
    import httpx

    from voice.proxy import default_ssl_context, resolve_proxy

    with httpx.Client(proxy=resolve_proxy(), trust_env=False,
                      verify=default_ssl_context(), timeout=300.0,
                      follow_redirects=True) as client:
        resp = client.get(source_url)
        resp.raise_for_status()
        return resp.content


def extract_pdf_text_layer(pdf_bytes: bytes) -> list[dict]:
    """Extract the real text layer of a PDF, one entry per page.

    Uses ``pdftotext -layout`` (one page per ``\\f``-separated
    chunk). Pages with fewer than :data:`MIN_PAGE_CHARS` characters
    of text are dropped — a scanned page contributes nothing, and a
    page of scattered single letters is not text. Returns ``[]``
    when the PDF has no extractable text layer at all (a scanned
    book). Raises ``RuntimeError`` when ``pdftotext`` is missing or
    the PDF cannot be read.
    """
    pdftotext = shutil.which("pdftotext")
    if not pdftotext:
        raise RuntimeError("pdftotext is not installed: no PDF text-layer extractor available")
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as handle:
        handle.write(pdf_bytes)
        pdf_path = Path(handle.name)
    try:
        proc = subprocess.run(
            [pdftotext, "-layout", str(pdf_path), "-"],
            capture_output=True, timeout=300,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"pdftotext timed out on this PDF: {exc}") from exc
    finally:
        try:
            pdf_path.unlink()
        except OSError:
            pass
    if proc.returncode != 0:
        raise RuntimeError(
            "pdftotext could not read this PDF: "
            + proc.stderr.decode("utf-8", "replace").strip()[:300]
        )
    text = proc.stdout.decode("utf-8", "replace")
    pages: list[dict] = []
    for index, chunk in enumerate(text.split("\f"), start=1):
        page_text = " ".join(chunk.split())
        if len(page_text) >= MIN_PAGE_CHARS:
            pages.append({"page": index, "text": page_text})
    return pages


def fill_library_text(payload: dict, fetcher=None) -> dict:
    """Fill one book's text layer: fetch its PDF, extract the text
    layer, merge it into the library source store.

    ``payload``: ``{"book_id", "title", "source_url"}``. ``fetcher``
    is an injectable ``(url) -> bytes`` (the tests inject a local
    fixture PDF; production fetches over HTTPS). A PDF with no text
    layer raises ``ValueError`` — the job ends ``failed`` with that
    reason, never with invented text.
    """
    book_id = (payload or {}).get("book_id")
    title = (payload or {}).get("title") or f"PCTB — {book_id}"
    source_url = (payload or {}).get("source_url")
    if not book_id or not source_url:
        raise ValueError("library_ocr_fill payload needs 'book_id' and 'source_url'")
    fetch = fetcher or _fetch_pdf_bytes
    pdf_bytes = fetch(source_url)
    if not pdf_bytes or not pdf_bytes.startswith(b"%PDF"):
        raise ValueError("the fetched file is not a PDF")
    pages = extract_pdf_text_layer(pdf_bytes)
    if not pages:
        raise ValueError(
            "no extractable text layer in this PDF (scanned book); "
            "OCR fill is not available in-product"
        )
    merged = merge_seeded_book(
        {
            "id": book_id,
            "title": title,
            "source_url": source_url,
            "method": "pdf-text-layer@pdftotext",
            "pages": pages,
        },
        run_note="library_ocr_fill background job",
    )
    return {"book_id": book_id, "pages_filled": merged["pages"],
            "books_total": merged["books_total"],
            "pages_total": merged["pages_total"]}


HANDLERS: dict = {
    "library_ocr_fill": fill_library_text,
}
