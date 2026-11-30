# Four studios + Study Studio (Master Plan 2 v3, Phase 8 — §12/§13)

Built 2026-11-30, on the `/api/v1` surface + the PWA drawers, joining
into the one Unique AI (never a separate app). Behaviour ported from
the old React studios on branch `stonic-feel-phase1`
(`DocumentStudio.tsx`, `MediaStudio.tsx`, `IslamicStudio.tsx`,
`GameStudio.tsx`, `StudyStudio.tsx`, `Library.tsx`, `SideBrowser.tsx`,
`lib/study.ts`) — the behaviour, not the React code: the new stack is
FastAPI + plain-JS PWA.

## Storage — real files, no new DB table

Studio files live on disk under the studio root (`Settings.studio_dir`,
default `~/.unique-ai/studios`, override `UNIQUE_AI_STUDIO_DIR`):

```
<root>/user_<id>/documents/index.json + <id>.json + <id>.html
<root>/user_<id>/media/index.json + <id>/file.<ext> + <id>/meta.json
<root>/user_<id>/games/index.json + <id>/game.html + <id>/project.json + <id>/game.zip
<root>/user_<id>/study/exams.json
```

There is deliberately NO new database table — the 15-table pin in
`test_postgres_ddl_compiles_for_all_tables` forbids one. Indexes are
written atomically (temp file + rename). All routes are owner-only
(reads `_current_owner`, mutations `_mutating_owner` → 423 under the
Master Lock); every mutation writes an audit row.

## Document Studio (T-17)

- 16 CV templates + 6 assignment templates, ported 1:1 from the old
  constants (`studios/documents.py`). White paper / black body text
  (user rule — colour only in headers, accents, borders).
- `GET /api/v1/studios/document/templates`, `POST/GET/PATCH/DELETE
  /api/v1/studios/document[/{id}]`, `GET .../document/{id}/download`
  (the rendered HTML file).
- **PDF export (v3 §12, added 2026-11-30):** `GET
  .../document/{id}/pdf` returns a REAL PDF — the stored HTML rendered
  through Chromium print-to-PDF (`studios/documents.py:render_pdf`,
  the Playwright Chromium the repo already drives for agent browser
  workspaces; no new dependency). A "PDF" button sits next to "Open"
  in the document list. A Chromium failure is an honest 502, never a
  fake file; the export is a read, so it works under the Master Lock
  like the HTML download.
- **Study handoff + standing video-to-document rule (user 2026-11-15):**
  pasted text is copied EXACTLY into the body — only the student's own
  name + ID are swapped in (header fields); a video link is stored AS
  GIVEN with the honest note that watching it needs the live model +
  internet on the user's laptop — the document never claims the video
  was watched.

## Media Studio (T-17)

- Upload (10 MB cap, same as workspace uploads), list, metadata,
  delete, file download.
- Real processing where the tool exists in the VM: `ffprobe` metadata
  (format, duration, width/height, codecs) and `ffmpeg` thumbnails
  (image resize or a video frame) + image resize. No Pillow in the venv
  (verified 2026-11-30) and no new dependency was added — ffmpeg does
  the image work.
- `GET /api/v1/studios/media/capabilities` reports honestly which
  tools exist; a missing tool means `available: false` and the
  processing endpoint returns 502 with the reason — never a claimed
  step that did not run.

## Islamic Studio (T-17)

- Quran verse lookup with authentic citation via the alquran.cloud API
  family already used for tilawat audio
  (`/v1/ayah/{surah}:{ayah}/editions/quran-uthmani,ur.jalandhry,en.sahih`,
  surah + search endpoints), real reciter audio streamed from
  cdn.islamic.network (Alafasy / Minshawi / Husary) — never TTS.
- Hadith: the six editions (Bukhari, Muslim, Abu Dawud, Tirmidhi,
  Nasa'i, Ibn Majah) from the fawazahmed0 hadith-api CDN.
- Duas + scholars + knowledge categories: the old constants, carried
  over with their source labels. Two duas keep their honest wording
  ("general collection reference; no number invented") — no fake number
  was added. The QA endpoint returns general guidance labelled
  "general guidance — not a cited source, not a fatwa".
- **Citation rule (binding):** a verse/hadith is only returned with the
  source the live API actually returned. Anything else is marked
  `verified: false` ("unverified — no source"), never presented as cited.
- Live check 2026-11-30 (this VM): Ayah 2:255 fetched live (200,
  Arabic + Urdu + English, citation "Quran 2:255"). The hadith fetch
  timed out once in-process via the egress proxy (30 s httpx timeout)
  while the same URL returned 200 via curl — live hadith verification
  in this VM is therefore UNCONFIRMED at the moment of writing; the
  endpoint returns an honest 502 on failure, and the test asserts the
  shaping with a stubbed transport plus a skip-on-failure live test.

## Game Studio (T-17)

- 6 playable Canvas modes (target, shooter, tank, air, fight, stealth)
  + the old keyword → mode mapping, ported unchanged.
- Idea → project → a REAL standalone playable HTML game file on disk
  (+ a real stored ZIP containing game.html + project.json, built with
  the old stored-ZIP algorithm ported to Python). No copyrighted
  characters, maps, music or assets; fictional gameplay only.
- `GET /api/v1/studios/game/modes`, `POST/GET/DELETE
  /api/v1/studios/game[/{id}]`, `GET .../game/{id}/play` (the HTML),
  `GET .../game/{id}/download` (the ZIP).

## Study Studio (T-18)

- Class picker (primary 1–5, middle 6–8, matric 9–10, inter 11–12,
  college/university) + 14 general subjects, ported from `lib/study.ts`.
- `GET /api/v1/study/levels`, `GET /api/v1/study/subjects`,
  `POST /api/v1/study/ask`, `POST /api/v1/study/revision-plan`,
  `POST /api/v1/study/practice`, `GET/POST/DELETE /api/v1/study/exams`,
  `POST /api/v1/study/assignment` (the Document Studio handoff above).
- **NO-LIE RULE (binding):** never invent facts, formulas or syllabus
  items. An answer comes ONLY from a verified source text — the seeded
  PCTB library store or text the user pasted. With no source the API
  answers `answered: false, reason: "no_source_text"` and invents
  nothing; the old Library TOPICS entries may be offered ONLY labelled
  "general guidance — not from the textbook".
- A revision plan is built ONLY from the exam date + topics the user
  names (one topic per day, last two days full revision). Practice
  questions are built ONLY from supplied source text — the "answer" is
  the source line itself.

## PCTB Library (T-18)

- Catalog: classes Pre-Primary–12, subjects by stage, the official
  PCTB E-Books portal link + the rehmanahmad.com mirror. Books are NOT
  hosted or copied here.
- `GET /api/v1/study/library/catalog`, `GET /api/v1/study/library/books`,
  `POST /api/v1/study/library/ask` (answers only from seeded page text,
  with a page citation).
- **The source store is EMPTY — honestly.** Seed attempts 2026-11-30
  (recorded in `studios/data/library_sources.json`):
  - pctb.punjab.gov.pk/E-Books → HTTP 404; direct `/system/files/`
    PDF links (via pectaa.edu.pk) → HTTP 404. The official host is
    dead from this VM.
  - rehmanahmad.com mirror reachable (200): Class 9 Biology PDF
    (13 MB, 260 pages) and Class 9 Chemistry PDF (56 MB) downloaded —
    both are scanned images; `pdftotext` extracts no usable text layer
    (Biology: 0 lines; Chemistry: scattered single letters) and no OCR
    (tesseract) exists in this VM.
  - So the API honestly reports "no source text available for this book
    yet" and the tests assert exactly that behaviour. Seeding later is
    one JSON entry in `studios/data/library_sources.json` (verbatim page
    text from a real fetched PDF only).

## Map additions (T-19) — see documentation/map.md

Phase 8 adds the major-cities layer (13 cities, coordinates verified
live against Nominatim 2026-11-30 — names, never dots alone), the
straight-line route display (honestly labelled "straight line, not road
routing"), the layer toggles, and the backend geocode proxy
(`GET /api/v1/map/geocode`, 1 req/s enforced server-side).

## Side Browser (T-35) — see documentation/web-pwa.md

A dedicated "user" workspace in the Phase 6 `WorkspaceManager`
(`browser/manager.py:USER_WORKSPACE_NAME`) — its own persistent
Chromium profile, isolated from all seven agents (T-16 holds:
`list_workspaces` still returns exactly the seven agents). Address
bar, navigate/read/screenshot through that workspace, Wikipedia
OpenSearch search (real results only), open-in-new-tab for
embed-forbidden hosts (YouTube, Facebook, Instagram, TikTok, X,
WhatsApp Web, Gmail, Google, Maps, Drive), and send-a-page-to-an-agent
via the existing `share_results` machinery.

## Voice command flip

`open_studio` is LIVE for every target from Phase 8
(`voice/commands.py:open_studio_event`, `available: true`); the WS
handler in `backend/main.py` uses it, and the PWA opens the real
drawer for document/media/islamic/game/study. See
`documentation/voice.md`.

## Tests

`tests/test_phase8_study_studios_map.py` — T-17 (each studio's core
flow end-to-end), T-18 (no-lie + citations), T-19 (map wiring + layers
+ route), T-35 (side-browser flows). Live-network tests (Quran ayah,
hadith, Wikipedia, geocode) skip — never fake — when the upstream
cannot be reached from this VM.

## Honest limits

- No live Gemini work in this VM (no key; mock provider only) — study
  answers therefore never come from the live model here; they come only
  from source text. On the user's laptop with the live model, the same
  no-lie rule governs (the model must say when it is unsure).
- A video link is never claimed watched; watching needs the live model
  + laptop.
- Tiles/geocoding need internet; the VM blocks OSM tiles directly
  (known, Phases 6/7) — the map handles it with an honest on-screen
  message.
- Live hadith + Wikipedia fetches through the VM egress proxy were
  flaky at build time (one 30 s timeout each; curl to the same URLs
  returned 200) — recorded, not hidden; the endpoints fail honestly
  with 502 and the tests skip on network failure.
