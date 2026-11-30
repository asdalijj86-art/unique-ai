"""Merge per-book seed JSON files into the PCTB library source store.

Usage (from the repo root):
    python3 scripts/seed_library_text.py --seeds-dir <dir> [--check]

Each seed file is one book:
    {"id": "pctb-9-بیالوجی", "title": "PCTB بیالوجی — Class 9",
     "source_url": "https://...", "method": "ocr-tesseract-eng@300dpi",
     "pages": [{"page": 12, "text": "verbatim page text"}, ...]}

Rules (NO-LIE):
- Only verbatim text from a real fetched PDF may be seeded. Never
  invented, paraphrased, or hand-written text.
- Page numbers are the PDF's printed page numbers where the book
  prints them, else the PDF page index (1-based); the chosen scheme
  is recorded per book in "page_scheme".
- Merging upserts by book id (a re-run replaces that book's pages).
- The store's provenance gains one entry per merge run.
- --check validates without writing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STORE_PATH = REPO_ROOT / "studios" / "data" / "library_sources.json"


def load_store() -> dict:
    data = json.loads(STORE_PATH.read_text(encoding="utf-8"))
    data.setdefault("seeded_books", [])
    data.setdefault("provenance", {})
    return data


def validate_seed(seed: dict, fname: str) -> list[str]:
    errors: list[str] = []
    if not isinstance(seed, dict):
        return [f"{fname}: seed is not a JSON object"]
    for key in ("id", "title", "source_url", "method", "pages"):
        if key not in seed or seed[key] in (None, ""):
            errors.append(f"{fname}: missing/empty {key!r}")
    pages = seed.get("pages")
    if not isinstance(pages, list) or not pages:
        errors.append(f"{fname}: 'pages' must be a non-empty list")
        return errors
    seen: set[int] = set()
    for entry in pages:
        if not isinstance(entry, dict):
            errors.append(f"{fname}: page entry is not an object: {entry!r}")
            continue
        page = entry.get("page")
        text = entry.get("text")
        if not isinstance(page, int) or page < 1:
            errors.append(f"{fname}: bad page number: {page!r}")
        elif page in seen:
            errors.append(f"{fname}: duplicate page {page}")
        else:
            seen.add(page)
        if not isinstance(text, str) or not text.strip():
            errors.append(f"{fname}: empty text on page {page!r}")
        elif len(text.strip()) < 20:
            errors.append(f"{fname}: suspiciously short text on page {page!r}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds-dir", required=True)
    parser.add_argument("--check", action="store_true",
                        help="validate only, do not write the store")
    parser.add_argument("--run-note", default="",
                        help="provenance note for this merge run")
    args = parser.parse_args(argv)

    seeds_dir = Path(args.seeds_dir)
    if not seeds_dir.is_dir():
        print(f"seeds dir not found: {seeds_dir}", file=sys.stderr)
        return 2
    seed_files = sorted(seeds_dir.glob("*.json"))
    if not seed_files:
        print(f"no *.json seed files in {seeds_dir}", file=sys.stderr)
        return 2

    store = load_store()
    by_id = {b.get("id"): b for b in store["seeded_books"]}
    errors: list[str] = []
    merged: list[str] = []
    for path in seed_files:
        try:
            seed = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            errors.append(f"{path.name}: unreadable ({exc})")
            continue
        errs = validate_seed(seed, path.name)
        if errs:
            errors.extend(errs)
            continue
        by_id[seed["id"]] = {
            "id": seed["id"],
            "title": seed["title"],
            "source_url": seed["source_url"],
            "method": seed["method"],
            "page_scheme": seed.get("page_scheme", "pdf-index-1-based"),
            "pages": seed["pages"],
        }
        merged.append(seed["id"])
    if errors:
        print("VALIDATION FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    if args.check:
        print(f"check OK: {len(merged)} book(s) valid: {', '.join(merged)}")
        return 0

    store["seeded_books"] = [by_id[k] for k in sorted(by_id)]
    total_pages = sum(len(b.get("pages", [])) for b in store["seeded_books"])
    store["provenance"].setdefault("fill_runs_2026_11_30", []).append({
        "merged_books": merged,
        "books_total": len(store["seeded_books"]),
        "pages_total": total_pages,
        "note": args.run_note or "seed merge via scripts/seed_library_text.py",
    })
    tmp = STORE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    tmp.replace(STORE_PATH)
    size = STORE_PATH.stat().st_size
    print(f"merged {len(merged)} book(s): {', '.join(merged)}")
    print(f"store now: {len(store['seeded_books'])} books, "
          f"{total_pages} pages, {size} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
