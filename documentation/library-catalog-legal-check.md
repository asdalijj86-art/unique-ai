# Library catalog — legal-use / detailed-accuracy check (95 books)

Re-audit List 2 item 30 (§13). Sources used: `studios/library.py`
(catalog logic), `studios/data/library_sources.json` (the seeded
source-text store + fetch provenance), `scripts/seed_library_text.py`
(seeding rules, read-only), and `master-plan-2-library-fix-report.md`
(the 72-empty breakdown). **No books were downloaded for this check**
— availability below is per the catalog/store records and the recorded
2026-11-30 fetch provenance, not a fresh live check. Anything that
could not be evidenced from those sources is marked UNVERIFIABLE.

## 1. What the "95-book catalog" is

The catalog is generated, not stored: `catalog_books()` in
`studios/library.py:145` builds one entry per class × subject
combination from `CLASSES` (Pre-Primary, 1–12) and
`SUBJECTS_BY_STAGE` (early 6, middle 7, matric 9, inter 10):

| Stage | Classes | Subjects each | Entries |
|---|---|---|---|
| early | Pre-Primary, 1–5 (6) | 6 | 36 |
| middle | 6–8 (3) | 7 | 21 |
| matric | 9–10 (2) | 9 | 18 |
| inter | 11–12 (2) | 10 | 20 |
| **Total** | | | **95** |

Verified by running `catalog_books()` (stdlib import, no network):
**95 entries** — count reproduced exactly
(log: `~/workspace/.tmp-p13-verify/library-catalog-analysis.log`).
Each entry has exactly these keys: `id, class, subject, title,
portal_url, mirror_url, source_text_available, pages_seeded`. The
`id` is `pctb-<class>-<subject>`; the `title` is `PCTB <subject> —
Class <class>`.

Note the distinction the user should not lose: this 95-entry catalog
is class × subject combinations. The old Library panel's "251-book"
figure was the rehmanahmad.com mirror's own book count (Pre-Primary
to 12th, online reader + official PDF), not a list Unique AI holds.
The new catalog does not enumerate 251 books; it links to the mirror.

## 2. Per-book source, availability, legal-use note

### 2.1 Sources named in the catalog (all 95 entries, identical)

- `portal_url` (every entry): `https://pctb.punjab.gov.pk/E-Books`
  — the official Punjab Textbook Board (PCTB) E-Books portal.
- `mirror_url` (every entry): `https://rehmanahmad.com/textbooks/punjab/`
  — the rehmanahmad.com mirror (a third-party mirror of PCTB books).
- Also defined in `studios/library.py` (not attached to catalog
  entries): `PECTAA_URL = https://pectaa.edu.pk/books-and-publications/`
  (PECTAA links page, used as a source of official PDF links in the
  2026-11-30 fetch attempts).

Per-book `source_url` (the exact mirror page the text came from) is
recorded only for the 23 seeded books — see §2.3. The 72 unseeded
books have no per-book URL in the catalog: both catalog URLs are the
same portal/mirror homepages for every entry, not a per-book link.
That is a **detailed-accuracy gap**: a user opening a catalog entry
gets the portal/mirror homepage, not the book's own page. (The old
Library panel built a per-book Open Library search URL and linked
the 251-book mirror listing; the new catalog does not even do that.)

### 2.2 Availability — 23 with text, 72 without (verified by count)

| | Books | Pages |
|---|---|---|
| Catalog total | 95 | — (catalog has no page counts) |
| With seeded source text (`source_text_available: true`) | **23** | **4,614** |
| Without any source text | **72** | — |

Verified by running `catalog_books()` + `seeded_books()`:
23/23 seeded ids are in the catalog; 0 seeded ids fall outside it;
72 catalog entries have `source_text_available: false`. Missing per
class: Pre-Primary 4, 1: 5, 2: 4, 3: 5, 4: 3, 5: 4, 6: 7, 7: 6, 8: 7,
9: 9, 10: 6, 11: 6, 12: 6 (= 72). Class 9 has **zero** seeded books —
the least-covered class in the catalog.

The 72-empty breakdown (from `master-plan-2-library-fix-report.md`
§"Still empty (72/95)", quoted, not re-verified here — re-verifying
it would need per-book mirror-page downloads, which this check does
not do):

- 26 ENGLISH-medium books (4,736 pages) — bulk OCR resumable, band not running.
- 32 URDU-medium books (4,401 pages) + 5 MIXED books — Azure AI Vision F0 route, key pending.
- 9 NO_MIRROR_PAGE books — no such book page on the mirror (catalog artefacts).

### 2.3 The 23 seeded books (verbatim from the store)

Every seeded book carries `id, title, source_url, method,
page_scheme, pages[]` (verbatim page text + 1-based page numbers).
All 23 `source_url`s point at rehmanahmad.com mirror pages
(`https://rehmanahmad.com/textbooks/class-<n>/<subject>/`); none
points at the official PCTB host (the official host was unreachable
— see §2.4). Methods: 11 × `pdftotext-text-layer (poppler, verbatim)`,
12 × `rapidocr-onnxruntime PP-OCRv4 @150dpi, confidence>=0.5,
word-segmentation repair`.

| Book id | Pages | Source (mirror page) | Method |
|---|---|---|---|
| pctb-Pre-Primary-انگلش | 104 | rehmanahmad.com/textbooks/pre-i/primer-english/ | RapidOCR |
| pctb-Pre-Primary-ریاضی | 112 | rehmanahmad.com/textbooks/pre-i/primer-math/ | RapidOCR |
| pctb-1-انگلش | 118 | rehmanahmad.com/textbooks/class-1/english/ | RapidOCR |
| pctb-2-انگلش | 126 | rehmanahmad.com/textbooks/class-2/english/ | RapidOCR |
| pctb-2-ریاضی | 148 | rehmanahmad.com/textbooks/class-2/math/ | RapidOCR |
| pctb-3-انگلش | 124 | rehmanahmad.com/textbooks/class-3/english/ | RapidOCR |
| pctb-4-انگلش | 136 | rehmanahmad.com/textbooks/class-4/english/ | RapidOCR |
| pctb-4-جنرل سائنس | 129 | rehmanahmad.com/textbooks/class-4/general-science/ | RapidOCR |
| pctb-4-ریاضی | 183 | rehmanahmad.com/textbooks/class-4/math/ | RapidOCR |
| pctb-5-انگلش | 153 | rehmanahmad.com/textbooks/class-5/english/ | RapidOCR |
| pctb-5-جنرل سائنس | 132 | rehmanahmad.com/textbooks/class-5/general-science/ | RapidOCR |
| pctb-7-سائنس | 153 | rehmanahmad.com/textbooks/class-7/general-science/ | pdftotext |
| pctb-10-پاکستان اسٹڈیز | 126 | rehmanahmad.com/textbooks/class-10/pakistan-studies/ | pdftotext |
| pctb-10-فزکس | 201 | rehmanahmad.com/textbooks/class-10/physics/ | pdftotext |
| pctb-10-کیمسٹری | 163 | rehmanahmad.com/textbooks/class-10/chemistry/ | pdftotext |
| pctb-11-بیالوجی | 406 | rehmanahmad.com/textbooks/class-11/biology/ | pdftotext |
| pctb-11-ریاضی | 229 | rehmanahmad.com/textbooks/class-11/math/ | pdftotext |
| pctb-11-فزکس | 262 | rehmanahmad.com/textbooks/class-11/physics/ | pdftotext |
| pctb-11-کیمسٹری | 563 | rehmanahmad.com/textbooks/class-11/chemistry/ | pdftotext |
| pctb-12-انگلش | 108 | rehmanahmad.com/textbooks/class-12/english-book-2/ | RapidOCR |
| pctb-12-بیالوجی | 350 | rehmanahmad.com/textbooks/class-12/biology/ | pdftotext |
| pctb-12-ریاضی | 208 | rehmanahmad.com/textbooks/class-12/math/ | pdftotext |
| pctb-12-کیمسٹری | 380 | rehmanahmad.com/textbooks/class-12/chemistry/ | pdftotext |
| **Total** | **4,614** | | |

Accuracy note on the seeded text itself: the 11 pdftotext books are
verbatim text-layer extraction; the 12 RapidOCR books are OCR output
(confidence ≥ 0.5, word-segmentation repair) — OCR text can contain
recognition errors, so "verbatim" holds for the text-layer books and
only "best-effort OCR" for the 12 RapidOCR books. Per-page accuracy
of the OCR books was not re-verified in this check.

### 2.4 Official-portal availability (recorded, not re-checked live)

From `library_sources.json` provenance (`attempts_2026_11_30`):

- `pctb.punjab.gov.pk/E-Books` → HTTP 404 from this VM.
- Direct `/system/files/` PDF links (via pectaa.edu.pk) → HTTP 404.
- rehmanahmad.com mirror reachable (200); Class 9 Biology PDF (13 MB,
  260 pp) and Class 9 Chemistry PDF (56 MB) downloaded — both scanned
  images with no usable text layer; no OCR (tesseract) in that VM.

Current (today's) reachability of either host is **UNVERIFIABLE**
from this check — no live fetch was made. The catalog's
`portal_url` may still be dead; the app does not check it.

### 2.5 Unmerged OCR seeds — 9 books, 1,420 pages (verified)

`~/workspace/.tmp-library-fix-verify/seeds-ocr/` holds 21 seed JSON
files. 12 are duplicates of already-seeded books. The other **9 are
genuinely unmerged** (verified by id comparison against the store;
page counts summed from the files):

| Seed file (unmerged) | Pages |
|---|---|
| pctb-6-انگلش | 128 |
| pctb-6-ریاضی | 192 |
| pctb-6-سائنس | 152 |
| pctb-6-کمپیوٹر سائنس | 111 |
| pctb-7-انگلش | 137 |
| pctb-7-ریاضی | 221 |
| pctb-7-کمپیوٹر سائنس | 111 |
| pctb-8-انگلش | 129 |
| pctb-8-ریاضی | 239 |
| **Total** | **1,420** |

Merging them (via `merge_seeded_book` / the Phase 12
`library_ocr_fill` job, with its validation rules) would take the
store to 32 books / 6,034 pages. The merge was **not** done here —
it is product work, and this package is verification-only. The seed
files themselves were only listed and counted, not validated page by
page; their OCR accuracy is likewise not re-verified here.

## 3. Legal-use assessment

What the code + store evidence supports:

1. **No book PDFs are hosted or copied by the app.** Verified: no
   `*.pdf` file exists under `studios/` or `backend/` in this tree;
   catalog entries contain links only (`portal_url`, `mirror_url`);
   `studios/library.py` states "Unique AI does NOT host or copy the
   books; the official free PDFs stay on the official site. No
   pirated / paid book is ever offered." The only book-derived
   content stored in-repo is **extracted page text** (verbatim
   text-layer extracts + OCR output) for 23 books in
   `studios/data/library_sources.json`, each with its `source_url`.
2. **The books are public, free government textbooks.** PCTB
   (Punjab Textbook Board) books are government-published school
   textbooks distributed free of charge; the official portal is the
   PCTB E-Books site and the mirror presents them as free. That is
   the basis on which the old Library panel and the new catalog treat
   them as free-to-link. This check relies on that public status as
   stated in the code/docs — it is not a legal opinion.
3. **Attribution is kept.** Every seeded book records its mirror
   `source_url`; every library answer cites the book + page
   (`ask_from_sources` / `answer_from_source`); the old TOPICS
   hand-written answers are labelled "general guidance — not from
   the textbook" and never presented as book text.
4. **No paid book is offered.** The catalog is generated from PCTB
   class/subject combinations only; no commercial publisher, paid
   title, or pirated source appears in the catalog code or store.

What is **UNVERIFIABLE** from here (marked, not asserted):

- **The rehmanahmad.com mirror's own legal standing.** It is a
  third-party mirror, not the official PCTB host. Whether PCTB
  authorises that mirror to redistribute the PDFs cannot be
  established from the repo, the store, or the mirror's homepage
  without a legal/licensing check of the mirror itself. All 23
  seeded books' text was extracted from PDFs fetched via that
  mirror. If the mirror is unauthorised, the extraction chain
  inherits that question — the app's "links only, no hosted copies"
  design limits exposure to the stored page *text*, but the text
  itself is still a copy of the books' content.
- **Current availability of any per-book mirror page** (no downloads
  were made; the 2026-11-30 provenance is the last recorded check).
- **Whether the 9 NO_MIRROR_PAGE entries really have no mirror page**
  (per the library-fix report; not re-checked live).
- **OCR accuracy of the 12 RapidOCR seeded books** (no per-page
  re-proof in this check).
- **Whether PCTB's terms permit storing extracted text** (as opposed
  to linking). The store holds 4,614 pages of extracted text
  in-repo; that is more than "linking". The code treats it as
  verbatim source text for citation; no PCTB licence text is quoted
  anywhere in the repo.

Recommendation (for the parent / user, not an action taken here):
before presenting the library as fully cleared, confirm (a) the
mirror's authorisation or switch seeding to PDFs fetched from the
official PCTB host when reachable, and (b) add per-book mirror URLs
to catalog entries so each entry links to its own book page instead
of the mirror homepage.

## 4. Detailed-accuracy findings (catalog as data)

1. Catalog count is exact: 95 = 36 + 21 + 18 + 20 (verified by run).
2. Seeded coverage is exact: 23 books / 4,614 pages (verified by run);
   72 entries have no text (verified by run).
3. All 23 seeded ids exist in the catalog; no orphan seeds.
4. **Per-book links are not per-book**: every entry shares the same
   two homepage URLs. A user cannot reach "the book" from its entry
   without navigating the portal/mirror themselves.
5. **Zahid Notes / Tayarri / Open Library links from the old panel
   are not in the new catalog** (see studios-spec-verification §2.5).
   The old panel offered three working fallbacks when PCTB was
   blocked; the new catalog offers one mirror homepage.
6. **Subject list quirk (accuracy, minor):** the `inter` stage
   subject list in `studios/library.py` ends with `"سولکس"` — that
   spelling appears in the code as written; whether it is the
   intended subject name (vs a typo) is not evidenced anywhere in
   the repo and is flagged here, not corrected.
7. The store's own provenance note is stale in wording: it says "No
   book is seeded yet — see the fetch attempts below" while the store
   now holds 23 seeded books. The note describes the 2026-11-30
   fetch attempts, but as a file-level statement it is now wrong.
   (Documentation wording only; the seeded data itself is unaffected.)

## 5. Evidence index

- Catalog logic: `studios/library.py:145` (`catalog_books`),
  `:37-58` (`CLASSES`, `SUBJECTS_BY_STAGE`), `:22-24` (portal /
  mirror / PECTAA URLs).
- Store: `studios/data/library_sources.json` (23 books, 4,614 pages;
  provenance `attempts_2026_11_30`).
- Analysis run (no downloads, stdlib import only):
  `~/workspace/.tmp-p13-verify/library-catalog-analysis.log`.
- 72-empty breakdown: `master-plan-2-library-fix-report.md`
  (lines 12, 34, 134, 245–260, 421–432) — quoted, not re-verified.
- Unmerged-seed comparison: seeds in
  `~/workspace/.tmp-library-fix-verify/seeds-ocr/` (21 files; 12
  duplicates of seeded books, 9 unmerged, 1,420 pages).
- No hosted PDFs: `find studios/ backend/ -name '*.pdf'` → none.

## 6. Phase 13 addendum (2026-12-01, coordinator — after the check above)

The 9 seeds in §2.5 were merged by the Phase 13 coordinator after
this check was written, so §2.5's "unmerged" status is now
superseded:

- Merge: `scripts/seed_library_text.py --check` first (9 books
  valid), then merged with provenance note "Phase 13: merge 9 OCR'd
  books classes 6-8 (1,420 pages), validated per
  seed-merge-report.md 2026-12-01". Commit `d81a2f0a` on
  `master-plan-2-phase13`.
- Store verified before/after: **23 books / 4,614 pages → 32 books /
  6,034 pages**; all 9 new ids present; `pctb-9-بیالوجی` still NOT
  seeded (held per library-fix report §7).
- Validation: `tests/test_library_text_fill.py` — **6 passed, RC=0**
  on the merged store (log `~/workspace/.tmp-p13-merge/` run).
- The "23 seeded / 4,614 pages" counts in §2.3 and §5 above now read
  **32 books / 6,034 pages**; the per-book analysis is unchanged.
  The 12 duplicate seeds remain duplicates (upserts, not new books).
- The stale provenance wording flagged in §4 ("No book is seeded
  yet") is unchanged by the merge — still stale wording, data
  unaffected.
