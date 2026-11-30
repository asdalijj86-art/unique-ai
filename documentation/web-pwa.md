# UNIQUE AI — Web App + PWA (Master Plan 2 v3, Phase 3)

Phase 3 (reordered per user decision 8: web app/PWA after the cloud
base) builds the client half of v3 §1 Hybrid and the dashboard of
v3 §25, Chromebook-first. Branch: `master-plan-2-phase3-web-pwa`.
App version stays **0.9.0** (the version is asserted in tests; no
bump was needed — Phase 3 adds client surface, not a new API
version).

## 1. Chromebook-first PWA

PWA is the primary route (user ruling: Chromebook FIRST; Crostini
Electron is NOT mandatory). Plain HTML/CSS/JS, no framework, no
build step — the stale-dist trap still applies: nothing here needs
compiling.

| File | What it is |
|---|---|
| `frontend/manifest.webmanifest` | name UNIQUE AI, `display: standalone`, `start_url: /`, dark navy theme/background `#0a1128`, icons 192 + 512 |
| `frontend/icons/icon-192.png`, `icon-512.png` | Real PNGs drawn programmatically (navy tile, blue→violet orb, gold ring, white "U"). No hotlinked icon. |
| `frontend/sw.js` | Service worker, cache `unique-ai-shell-v1` (versioned — bump the version when the shell changes). Cache-first app shell (`/`, `/app.js`, `/styles.css`, manifest, vendored MapLibre, both icons). Network-first for `/api/*` and `/health` with an honest offline fallback: HTTP 503 JSON `"Offline — the server is unreachable..."`, never a fake success. Third-party origins (map tiles, Nominatim) are left to the browser cache. |
| `backend/main.py` | Explicit `FileResponse` routes: `/manifest.webmanifest` (`application/manifest+json`), `/sw.js` (`application/javascript`, from the root so its scope covers the whole app), `/icons/icon-192.png`, `/icons/icon-512.png`. Still no `StaticFiles` mount — unknown `/api` paths still 404. |

### Install on the Chromebook

1. Start the server (`npm run build` is NOT involved — this is the
   Python backend): `.venv/bin/python -m uvicorn backend.main:app
   --host 127.0.0.1 --port 8000` and open http://127.0.0.1:8000.
   For a hosted install the same files are served by the free host
   (Cloudflare Pages in v3 §20) — the manifest and worker are
   host-independent.
2. In Chrome: menu → "Install UNIQUE AI" (or the install icon in the
   address bar). The app opens standalone, with the navy theme
   colour, and its own window — no Electron needed.
3. The first load caches the shell. Afterwards the dashboard opens
   offline; the top bar says **Offline** and lists what is
   unavailable (see §3).

### Offline behaviour (v3 §13/§18)

Available offline: the dashboard shell, local memory, the local
task queue, Piper, Whisper, alarm, Master Lock, local files, local
settings. Unavailable offline — shown in the top-bar pill's tooltip
and in the drawer text, never silently missing: Gemini cloud AI, web
search and live websites, cloud sync and backup, online
integrations, map tiles and city search. Work made offline is queued
in the sync queue and drains on reconnect (Sync screen → "Drain
queue now"; the pill shows the pending count).

## 2. Dashboard screens → endpoints

The existing dashboard is extended, not rebuilt. New top-bar
buttons open drawer screens; the home screen gains a "Cloud — free
tier" block fed by `GET /api/v1/status` + `GET /api/v1/cloud/status`.

| Screen | Calls (all real) |
|---|---|
| Dashboard/home | `GET /api/v1/status` (API version, app version, DB backend + schema v2, Master Lock) + cloud summary (providers configured, true 24/7). |
| Cloud Status | `GET /api/v1/cloud/status` — every provider as `configured` / `needs-credentials`, with its free limit. States PLAINLY that true 24/7 is **false** on the free tier and free servers sleep (first reply after sleep up to ~120 s). Wake check: URL input + `GET /api/v1/cloud/wake?url=` (owner-only), result shown as woke/not-woke with seconds. |
| Sync | `GET /api/v1/sync/changes` (history table: entity, operation, status incl. `conflicted`, version, timestamp; losing payload shown). `POST /api/v1/sync/conflicts/{id}/resolve` (`keep_new` / `keep_old`). `POST /api/v1/sync/restore/{id}` restores the preserved losing version — the new history row shows it as current. `GET /api/v1/sync/queue` + `POST /api/v1/sync/queue/drain` with the drained counts shown. |
| Sessions & Devices | `GET /api/v1/sessions` + `GET /api/v1/devices` tables. `DELETE /api/v1/sessions/{id}` revokes one session; `DELETE /api/v1/devices/{device_id}` revokes a whole device; lists reload after each revoke. Revoking the session you are using signs you out (the next call 401s and the app shows the login screen). |
| Account | `GET /api/v1/account/delete/status` + the two-step deletion flow: step 1 request (password re-auth, reason optional) → pending state with cancel (`POST .../cancel`) → step 2 confirm (password re-auth AGAIN + explicit confirm checkbox, `confirm=true`) → account deleted, user signed out. Wrong password at either step shows the 401 error and deletes nothing. Cancel clears the pending state. Retention limits are stated on screen (see `documentation/cloud-base.md` §6). |
| Agents (Phase 5) | `GET /api/v1/agents` — the seven agents with lifecycle state (`running`/`paused`/`stopped`), live workspace status + profile dir, open tasks, permissions. Start/Pause/Resume/Stop buttons call `POST /api/v1/agents/{name}/{action}` (stop sends `confirm=true` after a confirm dialog). |
| Controller (Phase 5) | Submit box → `POST /api/v1/controller/tasks`; routing table from `GET /api/v1/controller/routing` (retry limit 1 reassignment); recent tasks with progress + verification from `GET /api/v1/controller/tasks`; handoff trace from `GET /api/v1/controller/handoffs`. |
| Offline indicator | Top-bar pill: `navigator.onLine` + API reachability (`/health` poll) + pending queue count from `GET /api/v1/sync/queue`. |
| Studios (Phase 8) | Top-bar "Studios" button → `openStudios()` drawer with four tabs. Document: templates from `GET /api/v1/studios/document/templates`, create via `POST /api/v1/studios/document`, list + open (rendered HTML) + delete. Media: upload via `apiUpload` to `POST /api/v1/studios/media/upload`, list with real ffmpeg thumbnails, delete. Islamic: ayah lookup `GET /api/v1/studios/islamic/quran/ayah`, duas, hadith lookup, QA guidance (labelled). Game: idea → `POST /api/v1/studios/game`, list with Play (playable HTML in a new tab) + Download ZIP + delete. |
| Study Studio (Phase 8) | Top-bar "Study Studio" button → `openStudy()` drawer: class picker (`GET /api/v1/study/levels`) + subject picker (`GET /api/v1/study/subjects`), ask (`POST /api/v1/study/ask` — answers only from source text), revision plan (`POST /api/v1/study/revision-plan`), practice, exams (`GET/POST/DELETE /api/v1/study/exams`), PCTB library (`GET /api/v1/study/library/books`), assignment builder (`POST /api/v1/study/assignment`). |
| Side Browser (Phase 8) | Top-bar "Side Browser" button → `openSideBrowser()` drawer: address bar → `POST /api/v1/side-browser/navigate` (embed-forbidden hosts show the honest blocked message + "Open in a new tab"), Wikipedia search → `GET /api/v1/side-browser/wiki-search`, read page → `POST /api/v1/side-browser/read`, share to an agent → `POST /api/v1/side-browser/share`. |
| Map (Phase 8) | The centre-panel map gains the major-cities layer toggle, the search-markers toggle, and the route row (From/To → `POST /api/v1/map/route`, straight-line distance labelled on screen). City search falls back to the server geocode proxy (`GET /api/v1/map/geocode`) when the direct Nominatim call fails. See `documentation/map.md`. |

### Honest "not yet built" list (never fake controls)

Screens whose real backend belongs to a later phase say so in the
UI (Settings drawer → "Not yet built — honest list", plus notes in
the agent workspace and voice-settings drawers):

- Wake word "Hey Unique" + live alarm behaviour — Phase 7.
- ~~Four studios (Document, Media, Islamic, Game) + Study Studio
  content features — Phase 8.~~ **Built in Phase 8 (2026-11-30)** —
  the list entry is struck through, not deleted: the studios, Study
  Studio, map additions and Side Browser above are the Phase 8
  delivery. Voice `open_studio` opens them live (see
  `documentation/voice.md`).
- Integration actions beyond drafts — Phase 9. (The Integrations
  panel already honestly shows `needs-credentials` until then.)
- Per-person encrypted API-key store — open Phase 9 decision; keys
  are environment-only today (see §5).

## 3. Tests

`tests/test_phase3_web_pwa.py` — 18 tests (T-2, T-23, T-24, T-25,
T-27, T-37 in part, T-10/T-14). Full suite: **416 passed**
(398 old + 18 new), run twice — see the Phase 3 report.

## 4. Live-browser evidence (real Chromium, Playwright 1.49.1)

Run 2026-11-29 ~19:48 Muscat against a local uvicorn server
(`http://127.0.0.1:8000`, temp SQLite DB):

- Manifest loads (`name: UNIQUE AI`, `display: standalone`).
- Login through the real UI form works.
- Service worker registered, scope `http://127.0.0.1:8000/`.
- Cache `unique-ai-shell-v1` holds all 8 shell assets (index,
  app.js, styles.css, manifest, both MapLibre files, both icons).
- Cloud drawer renders the honest free-tier text ("True 24/7: NO",
  "0 of 6" providers configured).
- With the network cut, the page reloads from cache (brand visible)
  and the pill flips to **Offline**.
- With the server process killed, an authenticated `/api` fetch gets
  the worker's honest fallback: **HTTP 503**
  `{"detail": "Offline — the server is unreachable. Queued work will
  sync when you reconnect."}`.
- Evidence: `hidden_files/phase3-pwa-browser-check.json`,
  `hidden_files/phase3-pwa-offline-fallback.json`,
  `hidden_files/phase3-pwa-offline.png`, plus the two check scripts.

Two honest limits of that check: (1) Playwright's `set_offline`
does NOT cut localhost requests in this Chromium — the first offline
probe reached the server (which rightly 401'd the unauthenticated
fetch); the server-kill run is the real proof of the 503 fallback.
(2) The install prompt itself ("Install UNIQUE AI" in Chrome) was
not clicked — installability on the real Chromebook still needs his
laptop (T-37 full method, Phase 11).

## 5. What Phase 3 does NOT do (open items, unchanged)

- **Per-person encrypted API-key store: STILL not wired up.**
  `encrypt_secret` is never called for API keys; keys are env-only
  (`GEMINI_API_KEY`); no Secret model, no API-key endpoints. This is
  a Phase 9 decision item: add the store in Phase 9, or accept
  env-only — needs the user's word then, not now. Do not treat
  env-only keys as the finished design.
- **Live Postgres / Neon: NOT verified here.** No Neon account
  exists; no live Postgres connection was made. Needs his Neon
  account + a live test run (Phase 11).
- **Moji capability check: STILL open.** No Moji capability document
  exists anywhere reachable (see `documentation/cloud-base.md` §8).
  The check still needs (a) a written capability checklist and (b)
  his laptop. Nothing about Moji was invented here.
- **Old Render site:** read-only check 2026-11-29 ~19:49 Muscat —
  HTTP 200 in 0.70 s, old Urdu front still served, nothing changed.
  Upgrade-in-place vs a separate new home is still undecided (user
  decision 6: technical check first; the site is reachable and
  preserved).
- **V3-4 (size <1 GB):** working basis is TARGET, not hard gate
  (amendments §F) — not re-decided here. The PWA shell itself is
  small (8 cached assets, icons ~27 KB total); the <1 GB figure is
  about the full install incl. optional voice models, measured in
  Phase 11.
- **V3-10 (placement):** working basis is workspaces local + task
  engine split (amendments §F) — not re-decided here.

## 6. What remains for Phase 4

Per the reordered plan (decision 8) and the user's blanket go-ahead
(voice call 2026-11-29 — one permission covering ALL remaining
Master Plan 2 phases; Phase 4 starts immediately after Phase 3 is
reported, no per-phase go-ahead needed; paid services still need his
explicit approval each time): Phase 4 = UNIQUE and UNICA (v3 §3 —
two assistants, default = last preference, the other summoned by
name; distinct voices; shared memory; conversation survives a
switch). Genuine blockers for Phase 4: none — the personas API and
voice chain already exist from Plan 1; Phase 4 wires them to the v3
§3 rules and tests them (T-3, T-4, T-12 in part). Accounts still
needed from him (not blockers — do not stall the build on them):
his Neon account (for the live Postgres test, Phase 11) and, when
Phase 9 arrives, his decision on the per-person encrypted API-key
store.
