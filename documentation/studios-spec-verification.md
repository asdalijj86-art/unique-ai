# Studios — detailed-spec verification vs the old app (blocker D)

Re-audit List 2 item 27 (§12 / §30 D). Formal check of the four studios
+ Study Studio against the old app's detailed specs.

## 1. What "the old app" means here — and where its source was found

The old app's code was removed in Plan 1 Phase 9, and the Plan 1 branch
(`master-plan-1`, head `c1548b63`) contains **no studios code at all**
in its current tree (145 files; the only studio-adjacent file is
`core_brain/documents.py`). The Master Plan 1 document itself also
contains **no studios spec** — it never names Document/Media/Islamic/
Game/Study studios.

The old source **is reachable**, in this clone's git history (the old
`main` line, all ancestors of `main` head `db9a5e11`):

| Old component | Introducing commit | File (at that commit) |
|---|---|---|
| Document Studio | `9a132f61` "Add Document Studio (22 templates: 16 CV + 6 Assignment, live editor, PDF/Word/Print)" | `client/src/components/DocumentStudio.tsx` (254 lines) |
| Media Studio | `80bb9d76` "Add Media Studio: integrated Video Editor … + Photo Editor …" | `client/src/components/MediaStudio.tsx` (279 lines) |
| Islamic Knowledge Studio | `0f396eb4` "Add Islamic Knowledge Studio: Quran (114 surahs, 30 juz …), Hadith (6 collections), scholars, knowledge center, dua & azkar, Islamic Q&A, search, bookmarks, read aloud" | `client/src/components/IslamicStudio.tsx` (259 lines) |
| Game Studio | `db9a5e11` "Add Game Studio: 6 playable war/shooting/mission Canvas games …" | `client/src/components/GameStudio.tsx` (168 lines) |
| Study Studio + study system | `e9b54034` "Study system: complete answers for every class, exam prep, assignments/CVs" | `client/src/components/StudyStudio.tsx` (262 lines), `client/src/lib/study.ts` (525 lines), `server/study.js` (363 lines) |
| Library (PCTB) | `04a82278` + `2463747c` (2026-10-31 tools-version fixes) | `client/src/components/Library.tsx` (158 lines, at `2463747c`) |

The same files also exist in `~/workspace/unique-ai-backups/
tools-version-2026-10-31/` (client/server snapshot) — checked: it has
no `DocumentStudio`/`StudyStudio`/studio files of its own (only
`QuranReader.tsx`, `MediaTools.tsx` and friends), so the git-history
copies above are the authoritative old source. Old files were extracted
read-only with `git show <commit>:<path>` into
`~/workspace/.tmp-p13-verify/old/`; nothing was checked out or modified.

The governing spec for the *new* build is v3 §12 (four studios) and
§13 (Study Studio + PCTB Library), which are short bullet lists — the
detailed specs live only in the old code. This check therefore compares
old code vs new code feature by feature. Constant-list comparisons were
done by regex/AST extraction (log:
`~/workspace/.tmp-p13-verify/studios-diff.log`); the first extraction
run had three regex artefacts (CATEGORIES/DUAS double-counted to 15,
SUBJECTS over-matched to 19, a `Shafi\'i` escape artefact) — all three
were re-checked by block-scoped extraction and visual reads, and the
corrected figures are the ones below.

## 2. Per-studio verdicts

### 2.1 Document Studio — VERIFIED (constants 1:1; one export missing)

New: `studios/documents.py` + routes `GET/POST/PATCH/DELETE
/api/v1/studios/document*`, `GET .../download`, `GET .../pdf`
(`backend/main.py:4344-4439`).

| Old spec item (DocumentStudio.tsx @9a132f61) | New | Verdict |
|---|---|---|
| 16 CV templates, 6 assignment templates (22 total) | `CV_TEMPLATES` 16 + `ASG_TEMPLATES` 6 in `studios/documents.py` | **MATCH** — all 22 full dicts (id, name, kind, profession, primary, secondary, layout) compared by AST/regex extraction: **identical, 22/22** |
| CV fields (13): name, title, email, phone, address, objective, education, experience, skills, languages, certifications, achievements, references | `CV_FIELDS` in `studios/documents.py` | **MATCH** — identical 13/13 |
| Assignment fields (institution, student, roll, course, subject, teacher, date, title, references) | `ASG_FIELDS` | **MATCH** (9/9; spot-checked against the old component's assignment state) |
| White paper / black body text, colour only in headers/accents/borders | `_render_html` (`background:#fff;color:#000`) | **MATCH** |
| Live editor (click-field edit in the browser) | Server-side create/edit API + PWA Studios drawer (`frontend/app.js:3332 openStudios`) | **EQUIVALENT, different mechanism** — no in-browser live editor; editing goes through the API/drawer |
| PDF download (client-side `doc-pdf`) | Real PDF via Chromium print-to-PDF (`render_pdf()`, `GET .../pdf`; 18,689-byte `%PDF-` verified live in Phase 8) | **EQUIVALENT, different mechanism** — server-side instead of client-side |
| Word (.docx) download (`docx` lib) | **No `.docx` anywhere in the new tree** (grep: zero `docx` hits in `studios/`, `backend/main.py`) | **GAP — missing** (also re-audit List 2 item 62 / T-34) |
| Print button | HTML file the user can open/print; Chromium print-to-PDF is the print path | **EQUIVALENT** (no separate Print button) |
| Study handoff (assignment from pasted text / video link, name + ID swapped only) | `create_document(..., source={...})` + `TEXT_SOURCE_NOTE` / `VIDEO_SOURCE_HONEST_NOTE` | **MATCH** — including the honest "video NOT watched" note |
| Chat auto-fill of fields | Not a Document Studio feature in the old code (it was PaperStudio's); new takes fields via API | **N/A** |

**Verdict: VERIFIED with one gap (Word .docx export missing).**

### 2.2 Media Studio — PARTIAL (management ported; the editor was not)

New: `studios/media.py` + routes `/api/v1/studios/media*`
(`backend/main.py:4461-4552`).

| Old spec item (MediaStudio.tsx @80bb9d76) | New | Verdict |
|---|---|---|
| Upload multiple clips; 200 MB warning | `store_upload()` (upload/list/metadata/delete) | **MATCH** (management half) |
| Video Editor: trim start/end, join clips in order, 12 filters (`None, Cinematic, Horror, Romantic, Dark, Vintage, HDR, Neon Glow, Blur, Black & White, Professional Portrait, Social Media`), brightness/contrast, text overlay, subtitles, sticker, watermark | **None of these exist** in `studios/media.py` — its functions are only `capabilities, kind_for, probe_file, store_upload, list/get, make_thumbnail, resize_image, delete_media` | **GAP — missing** |
| Video export WebM via MediaRecorder (MP4 only if the browser supports it) | No export at all | **GAP — missing** |
| Photo Editor: crop, filters, brightness/contrast/sharpness/saturation, text, PNG download | No photo editing; `resize_image` (ffmpeg) only | **GAP — missing** (resize is the only overlapping operation) |
| Browser-only, no server upload; lightweight for a 4 GB Chromebook | New is server-side file storage + ffprobe/ffmpeg probe | **CHANGED, by design** — the new model is a server media library, not a browser editor |
| New in the new build: ffprobe probe, ffmpeg thumbnail/resize, honest `available: false` when the tool is absent | `capabilities()` (`studios/media.py:50`) | **ADDED** (not in the old spec) |

**Verdict: PARTIAL.** The file-management half is verified; the
entire editing half (trim/join/filters/text/subtitles/WebM export,
photo editing) was not ported. This is the same gap as re-audit List 2
item 26 ("Media Studio processing beyond probe/thumbnail/resize: NOT
BUILT"). The old editor was browser-only by design (it could not run
server-side as written), so a port would be a rebuild, not a copy —
but it is still a spec gap, not a verified equivalence.

### 2.3 Islamic Studio — VERIFIED (constants 1:1; three old features missing)

New: `studios/islamic.py` + routes `/api/v1/studios/islamic/*`
(`backend/main.py:4571-4665`).

| Old spec item (IslamicStudio.tsx @0f396eb4) | New | Verdict |
|---|---|---|
| QARIS 3: ar.alafasy, ar.minshawi, ar.husary | `QARIS` (`studios/islamic.py:26`) | **MATCH** — identical 3/3 |
| HADITH_EDITIONS 6: eng-bukhari, eng-muslim, eng-abudawud, eng-tirmidhi, eng-nasai, eng-ibnmajah | `HADITH_EDITIONS` | **MATCH** — identical 6/6 |
| SCHOLARS 9 (Bukhari, Muslim, Abu Hanifa, Malik, Shafi'i, Ahmad ibn Hanbal, Nawawi, Ibn Kathir, Mufti Muhammad Shafi) | `SCHOLARS` | **MATCH** — identical 9/9 (same names, works, notes) |
| CATEGORIES 10 (Tawheed, Salah, Wudu, Fasting, Zakat, Hajj/Umrah, Marriage/Family, Daily Sunnah, Seerah, Stories of the Prophets) | `CATEGORIES` | **MATCH** — identical 10/10 (same titles + texts) |
| DUAS 5 (Before Sleeping, Morning Azkar, Parents, Forgiveness, This World and Hereafter) with Arabic + Urdu + ref | `DUAS` | **MATCH** — identical 5/5 (same Arabic/Urdu/refs) |
| Quran: 114 surahs, Uthmani + Urdu (Jalandhry) + English (Sahih), via api.alquran.cloud | `fetch_surah`, `fetch_ayah` (`ALQURAN_BASE = https://api.alquran.cloud/v1`) | **MATCH** — same source, same 3 editions |
| Quran search (up to 20 matches) | `search_quran` | **MATCH** |
| Hadith by edition + number via jsdelivr hadith-api | `fetch_hadith` (`HADITH_BASE`, same jsdelivr path) | **MATCH** |
| Qari audio URL (Alafasy default) | `fetch_ayah` returns `audio_url` (`cdn.islamic.network/quran/audio/128/ar.alafasy/...`) | **PARTIAL** — audio URL is Alafasy-only; the old qari picker (3 qaris), playback speed and repeat-ayah controls have no new equivalent |
| Juz load (1–30) | No juz function or route | **GAP — missing** |
| Tafsir fetch (first free tafsir edition) | No tafsir function or route ("tafsir" in the new file is only a docstring word + scholar work names) | **GAP — missing** |
| Bookmarks (localStorage `unique-ai-quran-bookmarks`) | No bookmarks function, route, or storage | **GAP — missing** |
| Read aloud for explanations only (speechSynthesis, ur-PK/en-US) | No read-aloud path | **GAP — missing** |
| Islamic Q&A (keyword answers) | `qa_guidance()` (`POST /api/v1/studios/islamic/qa`) | **MATCH** (keyword guidance; unverified claims marked "unverified — no source" — a new, stricter rule than the old panel) |
| New in the new build: `verified` flags on DUAS (Quran-cited duas True, collection-general refs False) | `DUAS[*]["verified"]` | **ADDED** |

**Verdict: VERIFIED with four gaps (juz load, tafsir, bookmarks,
qari choice/speed/repeat + read-aloud).** All ported constants are
byte-identical; the gaps are whole old features with no new equivalent.

### 2.4 Game Studio — VERIFIED (modes/missions 1:1; live per-mode play not ported)

New: `studios/games.py` + routes `/api/v1/studios/game*`
(`backend/main.py:4666-4720`).

| Old spec item (GameStudio.tsx @db9a5e11) | New | Verdict |
|---|---|---|
| 6 modes: target, shooter, tank, air, fight, stealth | `MODES` (`studios/games.py:36`) | **MATCH** — identical 6/6 ids, labels, missions (all 6 mission strings compared: identical) |
| Description → mode keyword mapping (`pickMode`) | `pick_mode()` | **MATCH** (same keywords incl. Urdu) |
| Difficulties Easy/Normal/Hard | `DIFFICULTIES = ("Easy", "Normal", "Hard")` | **MATCH** |
| Downloadable standalone playable HTML + project ZIP (`game.html` + `project.json`, `fictional: true`) | `standalone_html()` + `make_zip()` (same stored-ZIP builder, same `project.json` shape) | **MATCH** |
| Downloaded HTML: one generic target-shooting loop for every mode (mode only in the title) | `standalone_html()` — the same generic loop, targets + HUD | **MATCH** — the port is faithful to the old downloadable artifact, including its genericness |
| **In-app live play**: per-mode distinct gameplay in the component's own canvas (enemies chase in shooter/tank/air with different score goals 100/80/120; target mode has its own timer/win rule; fight/stealth branches) | No in-app live canvas; `/play` serves the same generic standalone HTML | **GAP — missing**: the live per-mode gameplay was not ported. The downloadable file never had it either, so nothing the user could download is lost — but the old studio's in-app play experience is narrower in the new build |
| Fictional-only (no real people/places) | `fictional: true` in `project.json` | **MATCH** |

**Verdict: VERIFIED with one gap (live per-mode distinct gameplay).**
The shipped artifact (standalone HTML + ZIP) is a faithful port; only
the in-app live-play differentiation is missing.

### 2.5 Study Studio — VERIFIED (structure 1:1; answering model deliberately changed)

New: `studios/study.py` + routes `/api/v1/study/*`
(`backend/main.py:4739-4965`: levels, subjects, ask, revision-plan,
practice, exams, assignment, library catalog/books/ask).

| Old spec item (StudyStudio.tsx + study.ts + server/study.js @e9b54034) | New | Verdict |
|---|---|---|
| 5 levels: primary (1–5), middle (6–8), matric (9–10), inter (11–12), college/university | `STUDY_LEVELS` (`studios/study.py:34`) | **MATCH** — identical 5/5 ids, labels, class lists |
| 14 general subjects (urdu, english, maths, science, physics, chemistry, biology, islamiat, pakistan-studies, computer, history, geography, economics, art) | `STUDY_SUBJECTS` | **MATCH** — identical 14/14 |
| Class picker + subject picker; level/subject context carried into answers | `level_for_class`, `validate_context`, `POST /api/v1/study/ask` with `level_id/class_num/subject_id` | **MATCH** |
| Revision plan, practice/mock questions, exam time management, upcoming-exam line, next-class preparation | `revision_plan()`, `practice_from_source()`, exams CRUD (`add_exam/list_exams/delete_exam`), `POST /api/v1/study/revision-plan`, `/practice`, `/exams` | **MATCH** |
| Assignment/CV handoff to Document Studio (study context → template by level) | `POST /api/v1/study/assignment` → `create_document` with `assignment_template_for_level` | **MATCH** |
| Video-link / pasted-text source rules (copy exactly, swap only name + ID; never claim a video was watched) | `VIDEO_SOURCE_HONEST_NOTE` / `TEXT_SOURCE_NOTE` in `studios/documents.py`; same rules in `study.py` docstrings | **MATCH** |
| Voice orders («سٹڈی کھولو», open study) + study-message detection | Voice routing in `frontend/app.js` (`open_studio` / study guards) | **MATCH** (out of scope of this file check; covered by Phase 8/T-35) |
| **Answering**: old server answered "from the model's own knowledge" (live model via the brain; `server/study.js` docstring: "Answer the 2026 curriculum from the model's own knowledge; when unsure, say so plainly") | New answers **only** from a verified source text (pasted text or seeded library pages) via `answer_from_source()`; no live-model call exists in `studios/study.py`; without source text the API returns `answered: false` + labelled general guidance | **CHANGED, deliberately** — this is v3 §13's NO-LIE rule as specified in the plan (answers only from verified source text). It is a behaviour change vs the old app, not an oversight: the old app would answer any curriculum question from the model; the new one refuses without a source. Whether the user wants a live-model fallback for study answers is a product decision, not a verification failure — recorded here so it is visible |
| Old Library TOPICS hand-written answers (7 subjects: ریاضی، سائنس، بیالوجی، فزکس، کیمسٹری، انگلش، اردو — same chapters/answers) | `TOPICS` in `studios/library.py`, kept only as labelled "general guidance — not from the textbook", never presented as book-text answers | **MATCH** (verbatim content; stricter labelling) |
| Old Library sources: PCTB portal + rehmanahmad 251-book mirror + Zahid Notes + Tayarri + Open Library search | New catalog entries carry only `portal_url` (PCTB) + `mirror_url` (rehmanahmad punjab/); `PECTAA_URL` is defined but not attached to catalog entries | **GAP (partial)** — Zahid Notes, Tayarri and Open Library links are not in the new catalog. The 251-book mirror itself is the same host. See also the library-catalog check (`documentation/library-catalog-legal-check.md`) |

**Verdict: VERIFIED with two recorded differences (deliberate
source-only answering; Zahid/Tayarri/Open Library links not carried
over).**

## 3. Summary table

| Studio | Constants / structure | Behaviour | Verdict |
|---|---|---|---|
| Document | 22/22 templates identical; 13/13 CV fields | PDF equivalent; **Word .docx missing** | **VERIFIED — 1 gap** |
| Media | n/a (no constants ported) | Management ported; **whole editor missing** (trim/join/filters/text/subtitles/WebM export, photo editing) | **PARTIAL** |
| Islamic | QARIS 3/3, Hadith 6/6, Scholars 9/9, Categories 10/10, Duas 5/5 — all identical | Quran/Hadith/search/Q&A ported; **juz, tafsir, bookmarks, qari choice/speed/repeat, read-aloud missing** | **VERIFIED — 4 gaps** |
| Game | Modes 6/6, missions 6/6 identical; ZIP/HTML shape identical | Downloadable artifact faithful; **live per-mode gameplay missing** | **VERIFIED — 1 gap** |
| Study | Levels 5/5, subjects 14/14 identical; TOPICS 7/7 verbatim | Structure + handoff ported; **answering deliberately changed to source-only** (v3 NO-LIE rule); library links partially carried | **VERIFIED — 1 deliberate change + 1 gap** |

## 4. What blocker D is, after this check

Blocker D ("old studios' detailed specs vs v3 §§12–13") is now
**checked, not open**: the old source was located (git history, not
the Plan 1 branch tip and not the tools-version backup alone), every
old constant list was compared, and every gap is named above. The
check does **not** close the gaps — Media Studio editing, Islamic
juz/tafsir/bookmarks/qari-controls/read-aloud, Document Word export,
Game live per-mode play, and the Study live-model question remain
unbuilt/undecided. Closing them is product work for a later phase,
not verification work.

## 5. Evidence index

- Old sources (read-only `git show` extracts):
  `~/workspace/.tmp-p13-verify/old/` — `DocumentStudio.tsx`,
  `MediaStudio.tsx`, `IslamicStudio.tsx`, `GameStudio.tsx`,
  `StudyStudio.tsx`, `study.ts`, `study-server.js`, `Library.tsx`.
- Constant-diff run: `~/workspace/.tmp-p13-verify/studios_diff.py`,
  log `~/workspace/.tmp-p13-verify/studios-diff.log` (plus the
  block-scoped re-extraction runs in this session's shell history for
  the three corrected artefacts).
- New code: `studios/documents.py`, `studios/media.py`,
  `studios/islamic.py`, `studios/games.py`, `studios/study.py`,
  `studios/library.py`; routes `backend/main.py:4344-4965`; drawers
  `frontend/app.js:3332,3508`.
- Plan text: v3 §12/§13 in
  `master-plan-2-zero-to-complete-rebuilt-edition.md`; Master Plan 1
  document (no studios spec — checked by full read).
- Tests: `tests/test_phase8_study_studios_map.py` +
  `tests/test_library_text_fill.py` — a fresh run was attempted and
  **blocked by a runtime user-confirmation gate** (see §6); no fresh
  counts are claimed. Phase 8/12 recorded results (T-17, T-18) are
  quoted from the acceptance docs, not re-run here.

## 6. Test evidence

- A pytest run of `tests/test_phase8_study_studios_map.py` +
  `tests/test_library_text_fill.py` (shared venv, disk-backed
  `TMPDIR=~/workspace/.tmp-p13-verify`) was attempted on 2026-12-01
  ~16:58 Muscat and **did not complete: the run went to
  `pending_user_confirmation` in the runtime (session
  `proc_50d4559788b9`) and was stopped by the worker — no test counts
  are claimed from it.** The runtime gate appears to be the same
  execution-risk check recorded in the re-audit (§9 constraint note:
  executing repo code needs explicit approval). The parent agent can
  re-run these two files when the gate is cleared; the log file
  `~/workspace/.tmp-p13-verify/studios-library-tests.log` contains
  only the tail of the blocked run (empty — the run produced no
  output before being gated).
- The verification in this document therefore rests on static
  evidence (file + symbol + constant comparison), not on a fresh test
  run. The Phase 8 / Phase 12 test results for these studios (T-17,
  T-18 PASS, 23/23 books) are as recorded in the Phase 12 acceptance
  docs and the re-audit — quoted, not re-run here.
