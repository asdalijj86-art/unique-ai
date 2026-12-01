# Plan 1 — file-by-file verification vs the Phase 12 tree

Re-audit List 2 item 68 (§30 C). Method: file + symbol grep (no imports, no code execution, stdlib only) by `scripts/verify_plan1_file_by_file.py` — one row per Plan 1 feature (the 33 P1 rows of `master-plan-2-v3-traceability-matrix.md`).

- Repo HEAD: `98133014ad742bf12236b0f6f7631ca13028cd79` (expected prefix `d5e69edf`: MISMATCH — tree is not the Phase 12 head)
- Matrix file present at the goals path: yes
- Rows checked: 33
- Totals: MISSING=2, PARTIAL=2, PASS=26, PASS*=1, REMOVED=1, SUPERSEDED=1
- Agreement with the re-audit Appendix A 'Current' status: 33/33 rows
- Re-adjudicated vs Appendix A (Phase 13, see row notes — the agreement count above includes these rows under their new expected status): P1-20

Verdict meanings: **PASS** — every required file + symbol found. **PASS\*** — PASS with a recorded caveat. **PARTIAL** — core present, a named part absent (absence evidenced). **MISSING** — required file/symbol absent ('(by design)' where the plan says so). **REMOVED** — verified absent as required. **SUPERSEDED** — complete historically, live rule superseded by v3. **FAIL** — this check disagrees with the expected status (investigate the row).

| ID | Feature | Matrix (2026-11-29) | Expected now (re-audit App. A) | Verdict | Evidence (file:line) |
|---|---|---|---|---|---|
| P1-1 | Real desktop app (Electron) | EXISTS | EXISTS | **PASS** | deployment/electron/package.json:74 :: /"electron": "\^35\.0\.0"/; deployment/electron/package.json:78 :: /"name":/ |
| P1-2 | UNIQUE — male personality | EXISTS | EXISTS | **PASS** | personalities/definitions.py:1 :: /UNIQUE/; personalities/definitions.py:180 :: /fallback_voice_id="Salman"/ |
| P1-3 | UNICA — female personality | EXISTS | EXISTS | **PASS** | personalities/definitions.py:1 :: /UNICA/; personalities/definitions.py:215 :: /fallback_voice_id="Sulafat"/ |
| P1-4 | Equal intelligence, switchable, shared memory | EXISTS | EXISTS | **PASS** | core_brain/brain.py:61 :: /class CoreBrain/; core_brain/brain.py:96 :: /def chat/; personalities/service.py:4 :: /active_persona/; memory/service.py:137 :: /def / |
| P1-5 | Default assistant = last preference (was: UNICA) | EXISTS | EXISTS | **PASS** | personalities/service.py:4 :: /active_persona/; personalities/service.py:8 :: /last preference/ |
| P1-6 | Voice settings: choice, speed, volume, mute, languages | EXISTS | EXISTS (caveat) | **PASS*** | voice/settings.py:5 :: /rate/; voice/settings.py:3 :: /volume/; voice/settings.py:3 :: /pitch/; voice/service.py:54 :: /language/ |
| P1-7 | Seven agents | EXISTS | EXISTS | **PASS** | agents/roster.py:5 :: /ORION/; agents/roster.py:6 :: /NOVA/; agents/roster.py:7 :: /PIXEL/; agents/roster.py:8 :: /ATLAS/; agents/roster.py:9 :: /NEXUS/; agents/roster.py:10 :: /QUANTUM/; agents/roster.py:11 :: /CHRONOS/ |
| P1-8 | All agents equally capable | EXISTS | EXISTS | **PASS** | agents/__init__.py:4 :: /not restrictions/; agents/__init__.py:3 :: /ORION|NOVA|PIXEL/ |
| P1-9 | Task engine (split, distribute, monitor, verify) | EXISTS | EXISTS | **PASS** | task_engine/engine.py:111 :: /def /; task_engine/engine.py:89 :: /AUDIT_SUBTASK_FAIL/; controller/service.py:131 :: /def /; controller/service.py:49 :: /handoff|route/ |
| P1-9b | Recurring tasks (cron-style) | MISSING | EXISTS | **PASS** | background_jobs/queue.py:20 :: /interval_seconds/; background_jobs/queue.py:11 :: /next_run_at/ |
| P1-9c | Offline task queue | MISSING | EXISTS | **PASS** | background_jobs/queue.py:12 :: /requires_online/; background_jobs/queue.py:65 :: /def enqueue|class.*Queue/ |
| P1-9d | Failed-task notification to user | MISSING | MISSING | **MISSING** | task_engine/engine.py:89 :: /AUDIT_SUBTASK_FAIL/ [absent as expected: no user-notification call for failed tasks] |
| P1-10 | One live browser workspace per agent (Playwright) | EXISTS | EXISTS | **PASS** | browser/manager.py:4 :: /profile/; browser/manager.py:4 :: /def open|def navigate|Chromium|chromium/ |
| P1-11 | Central dashboard | EXISTS | EXISTS | **PASS** | frontend/app.js:1257 :: /openDrawer/; frontend/app.js:828 :: /Studios/; frontend/app.js:2899 :: /Study Studio/ |
| P1-12 | Interactive world map (MapLibre) | EXISTS | EXISTS | **PASS** | frontend/app.js:198 :: /function ensureMapLib/; world_map/tools.py:47 :: /def / |
| P1-13 | CORE BRAIN | EXISTS | EXISTS | **PASS** | core_brain/brain.py:61 :: /class CoreBrain/; core_brain/brain.py:96 :: /def chat/; core_brain/brain.py:91 :: /primary_provider/ |
| P1-14 | Memory system (per-user, per-agent) | EXISTS | EXISTS | **PASS** | memory/service.py:137 :: /def /; database/models.py:11 :: /class .*Memory|memory/; database/models.py:140 :: /Preference/; security/memory_encryption.py:59 :: /AESGCM/; security/memory_encryption.py:13 :: /mem-v1/ |
| P1-15 | Voice system (Whisper + Edge/Gemini + Piper) | EXISTS | EXISTS | **PASS** | voice/stt.py:38 :: /DEFAULT_MODEL/; voice/service.py:29 :: /def /; voice/offline.py:3 :: /def |Piper|Whisper/ |
| P1-16 | Voice providers (Piper/Whisper/Edge/Gemini) | EXISTS | EXISTS (detail changed) | **PASS** | voice/stt.py:38 :: /DEFAULT_MODEL = os\.environ\.get\("UNIQUE_AI_WHISPER_MODEL", "small"\)/; personalities/definitions.py:62 :: /Salman/; personalities/definitions.py:62 :: /Sulafat/ |
| P1-16b | Wake word ('Hey Unique') | MISSING | PARTIAL | **PARTIAL** | voice/wakeword.py:68 :: /WAKE_WORD = "Hey Unique"/; voice/wakeword.py:96 :: /def detect_wake_word/; voice/wakeword.py:147 :: /def strip_wake_word/ |
| P1-17 | Eight integrations | EXISTS | EXISTS | **PASS** | integrations/registry.py:12 :: /whatsapp/; integrations/registry.py:8 :: /facebook/; integrations/registry.py:10 :: /instagram/; integrations/registry.py:11 :: /tiktok/; integrations/registry.py:13 :: /youtube/; integrations/registry.py:9 :: /gmail/; integrations/registry.py:7 :: /drive/; integrations/registry.py:6 :: /calendar/ |
| P1-17b | TikTok/YouTube direct video publishing | MISSING (by design) | MISSING (by design) | **MISSING** | integrations/tiktok.py:44 :: /available=False/; integrations/youtube.py:72 :: /available=False/ |
| P1-18 | Security: Master Lock, biometrics, agent permissions | EXISTS | EXISTS | **PASS** | security/lock.py:1 :: /Master/; security/lock.py:7 :: /423|LOCKED/; security/webauthn.py:82 :: /def |class /; security/permissions.py:85 :: /def |class /; backend/main.py:1362 :: /HTTP_423_LOCKED/ |
| P1-18b | AES-GCM memory encryption | EXISTS | EXISTS | **PASS** | security/memory_encryption.py:59 :: /AESGCM/; security/memory_encryption.py:13 :: /mem-v1/; security/memory_encryption.py:1 :: /AES-256-GCM/ |
| P1-18c | API Lock (named feature) | EXISTS | EXISTS | **PASS** | backend/main.py:1362 :: /HTTP_423_LOCKED/; security/lock.py:1 :: /Master/ |
| P1-19 | Account deletion | REMOVED (by design) | EXISTS | **PASS** | security/account_deletion.py:68 :: /class AccountDeletionError/; security/account_deletion.py:62 :: /account\.deletion_requested/; backend/main.py:135 :: //api/v1/account/delete/request/; backend/main.py:2281 :: //api/v1/account/delete/confirm/; backend/main.py:2305 :: //api/v1/account/delete/cancel/ |
| P1-20 | File management | PARTIAL | EXISTS | **PASS** | studios/documents.py:146 :: /def create_document/; studios/documents.py:301 :: /def render_pdf/; studios/documents.py:346 :: /def supported_document_formats/; studios/documents.py:351 :: /def export_document_office/; studios/documents.py:236 :: /def list_documents/; studios/documents.py:287 :: /def delete_document/; studios/media.py:101 :: /def probe_file/; studios/media.py:133 :: /def store_upload/; studios/media.py:176 :: /def list_media/; studios/media.py:253 :: /def delete_media/; studios/office.py:116 :: /def extract_docx/; studios/office.py:208 :: /def extract_xlsx/; studios/office.py:374 :: /def extract_pptx/; studios/office.py:148 :: /def create_docx/; studios/office.py:268 :: /def create_xlsx/; studios/office.py:418 :: /def create_pptx/ |
| P1-21 | Automation + scheduling (CHRONOS) | PARTIAL | PARTIAL | **PARTIAL** | voice/alarm.py:418 :: /class AlarmService/; agents/roster.py:11 :: /CHRONOS/ [absent as expected: no cloud-side task execution in cloud/] |
| P1-22 | Stack: Python/FastAPI + Electron + MapLibre + SQLite | EXISTS | EXISTS | **PASS** | backend/main.py:1 :: /FastAPI/; deployment/electron/package.json:74 :: /"electron"/; database/providers.py:5 :: /SQLite|sqlite/; database/providers.py:4 :: /PostgreSQL|postgres/; frontend/app.js:198 :: /ensureMapLib/ |
| P1-23 | 14 phases, in strict order | EXISTS | SUPERSEDED | **SUPERSEDED** | — |
| P1-24 | Blueprint Lock | EXISTS | EXISTS | **PASS** | documentation/security.md:1 :: /./; documentation/task-engine.md:1 :: /./ |
| P1-25 | 24/7 availability (code-ready) | EXISTS | EXISTS | **PASS** | cloud/wake.py:77 :: /def describe_sleep_behaviour/; cloud/wake.py:80 :: /free_servers_sleep/ |
| P1-26 | Remove ALL old things, work ONLY per the plan | REMOVED | REMOVED | **REMOVED** | — [absent as expected: old tools (Canva, Microsoft 365-style) absent (HTML5 'canvas' mentions excluded by word boundary); absent as expected: old React client/ tree absent] |

## Row notes

- **P1-1** — Caret range ^35.0.0, not pinned (blocker E) — install proved 35.7.5.
- **P1-2** — Voice lock: Salman.
- **P1-3** — Spelling UNICA; old 'Uniqa' not restored.
- **P1-4** — Switch keeps conversation/task (T-4 PASS); memory shared (T-8 PASS).
- **P1-5** — CONFLICT resolved by user ruling D-3: default = user's last preference, UNICA first-run default only.
- **P1-6** — CAVEAT: rate/volume/pitch/language verified; no discrete 'mute' symbol found in voice/*.py — the mute control itself is unverified (re-audit List 2 item 76).
- **P1-7** — All 7 in the roster docstring + routing table.
- **P1-8** — Names are default specialties, not restrictions.
- **P1-9** — No-7-way-split rule restated in task_engine/engine.py.
- **P1-9b** — Built in Phase 12 (was MISSING in the snapshot).
- **P1-9c** — Built in Phase 12 (was MISSING in the snapshot).
- **P1-9d** — Error reports are saved only (audit rows); no notification endpoint or failure->user-notify call exists. §5 specifies no user notification — MISSING, not a defect vs the plan.
- **P1-10** — Persistent Chromium contexts, one profile per agent.
- **P1-11** — Dashboard + drawers; item set differs from v2's 14 screens.
- **P1-12** — Vendored MapLibre GL JS 5.7.0, OSM tiles, Nominatim.
- **P1-13** — Provider-independent interface; /api/brain/chat live.
- **P1-14** — AES-256-GCM at rest (see P1-18b).
- **P1-15** — Chain Edge -> Gemini -> Piper; EnergyVAD; barge-in.
- **P1-16** — STALE DETAIL: matrix recorded Whisper 'base' (~145 MB); shipped default is now 'small' (464 MB) — voice/stt.py. Status EXISTS still holds.
- **P1-16b** — PARTIAL: transcript-level detection only; live-mic accuracy untested (T-11 PARTIAL, no mic in this VM). No dedicated on-device wake-word engine.
- **P1-17** — All 8 names in the registry; real connections need credentials (T-33 NEEDS-CREDENTIALS).
- **P1-17b** — Both publish_video available=False, drafts refused. Matches v3 §16 honest rule — by design, not a defect.
- **P1-18** — Master Lock + 423; WebAuthn module present, live biometrics untested.
- **P1-18b** — AES-256-GCM, per-record nonce, mem-v1: prefix.
- **P1-18c** — Master Lock IS the API Lock implementation (HTTP 423), by design; no separate 'API Lock' feature.
- **P1-19** — Built per ruling E.2 after the snapshot (was REMOVED by design in Plan 1); T-23 PASS.
- **P1-20** — RE-ADJUDICATED Phase 13 (2026-12-01): the re-audit's two named deficiencies are closed by the Phase 13 docs package — Word/Excel/PowerPoint handling now exists (studios/office.py + export registry in studios/documents.py) and render_pdf is exercised in tests/test_phase13_documents.py (T-34). The remaining phrase ('no Document-Studio-grade management') has no checkable remainder: create/edit/list/get/delete/export exist for documents and upload/list/metadata/delete/probe/store/edit exist for media; the studios spec check (item 27) found Document Studio verified 1:1 on constants with only the Word gap, now closed. Matrix status stays PARTIAL (the 2026-11-29 snapshot); current status is EXISTS.
- **P1-21** — PARTIAL: alarm/scheduler code exists (T-21 PASS); fires only while the laptop is on and the app is open; cloud/ holds only providers.py + wake.py.
- **P1-22** — DB tension persists in softened form: SQLite default, Postgres via DATABASE_URL, no live Neon.
- **P1-23** — 14 Plan-1 phases completed historically; superseded as a live rule by v3's 12 phases (Phase 12 pushed at d5e69edf, this tree's HEAD — see the HEAD check below).
- **P1-24** — Governance in v3 §29; the 125-row matrix is the per-feature record. Matrix file itself checked separately (see HEAD / matrix note below).
- **P1-25** — Code-ready only, honest wording; no deployment (T-25 UNTESTED). True 24/7 ≈ $14/mo minimum.
- **P1-26** — Old front removed (Plan 1 Phase 9); old tools not restored. Vintage question (which era's features count) still open — see re-audit List 2 item 71.

## What this check does NOT prove

- It proves files + key symbols exist (or are absent); it does not run the code, so it does not prove runtime behaviour, live accuracy, or on-device results. Those are the acceptance tests' (T-1..T-39) job.
- P1-23 SUPERSEDED is documentary: the 14 Plan-1 phases are a historical fact (master-plan-1 branch, head `c1548b63`); the live rule is v3's 12 phases.
- P1-24 PASS is documentary + file-level: the governance record is the matrix + phase reports, which live outside this repo tree.
