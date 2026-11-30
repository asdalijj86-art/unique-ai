"""Master Plan 2 v3, Phase 8 — the four studios + Study Studio (v3 §12/§13).

One package, plain Python, no new dependencies:

- ``common`` — per-user studio directories on disk + a JSON index per
  studio. Files are REAL files (a document is a file you can open), and
  there is deliberately NO new database table: the 15-table pin in
  ``test_postgres_ddl_compiles_for_all_tables`` forbids one.
- ``documents`` — Document Studio: CV + assignment templates ported
  from the old React DocumentStudio (16 CV + 6 assignment templates),
  stored as JSON + rendered HTML.
- ``media`` — Media Studio: upload + ffprobe probe + ffmpeg thumbnail /
  resize. ffmpeg/ffprobe are system binaries, not a Python dependency;
  when a tool is absent the capability is reported honestly as
  unavailable — never a claimed step that did not run.
- ``islamic`` — Islamic Studio: Quran verse lookup with authentic
  citation via the alquran.cloud API family (already used for tilawat
  audio), hadith editions, duas with source labels. Anything not fetched
  from a real source is marked "unverified — no source", never
  presented as cited.
- ``games`` — Game Studio: idea → project → a REAL standalone playable
  HTML game file on disk (+ a stored ZIP), ported from the old React
  GameStudio (6 Canvas modes, no copyrighted assets).
- ``study`` — Study Studio: class levels, 14 general subjects, revision
  plans, practice from source text only, exam tracking, assignment/CV
  handoff to Document Studio. NO-LIE RULE (binding): never invent
  facts, formulas or syllabus items — an answer comes only from a
  verified source text (library seed or text the user pasted), or the
  API says so honestly.
- ``library`` — PCTB library catalog + the source-text store. The store
  is seeded ONLY from real fetched PCTB PDFs; on 2026-11-30 the fetch
  attempts found the official host dead (pctb.punjab.gov.pk 404) and the
  mirror copies scanned images with no usable text layer and no OCR in
  this VM — so the shipped store is EMPTY and the API honestly reports
  "no source text available for this book yet" (see
  ``data/library_sources.json`` provenance + ``documentation/studios.md``).
"""

from __future__ import annotations
