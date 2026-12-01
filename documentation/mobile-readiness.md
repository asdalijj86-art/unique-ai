# Mobile readiness (Master Plan 2 v3, Phase 12 — §19 future mobile phase)

**Date:** 2026-12-01 (Asia/Muscat) · **Branch:** `master-plan-2-phase12-final-release`
**Status:** READY as a foundation — the API, UI and data architecture
are mobile-ready. A native mobile app is NOT built (v3 §19: mobile is
a future phase, after Chromebook PWA → Web+PWA → Windows 11 →
macOS/Linux → Windows 10 → Windows 8/8.1 light web). A real-device
install and real-device testing are NOT done here — they stay
UNTESTED until the future mobile phase.

## What was verified in Phase 12

### (a) Mobile viewport — live browser probe (390×844)

`~/workspace/.tmp-phase12-verify/live_browser_phase12.py`, **16/16
checks passed** (desktop 1366×768 re-check + mobile):

- Dashboard loads after UI login at 390×844.
- **Zero horizontal overflow** (`documentElement.scrollWidth -
  innerWidth == 0`) on the dashboard, after a chat round-trip, and
  with the Platforms drawer open.
- Chat round-trip works on mobile (user message + assistant reply).
- The Platforms drawer opens and is visible on mobile.
- Zero page/console errors, zero failed local requests on both
  viewports.
- Desktop re-check in the same run: light-mode class matches the
  live profile, map canvas present, **13 city labels** (Muscat,
  Dubai, Karachi, Lahore, Islamabad, Makkah, Madinah, Cairo, …).
- Screenshot: `live-browser-phase12-mobile.png` (dashboard:
  `live-browser-phase12-dashboard.png`).

Phase 10 already measured **mobile 390px overflow 0px**; Phase 12
re-proves it on the final build, with chat and drawers exercised.

### (b) API surface — mobile-ready (audit)

- **Versioned:** the current surface is `/api/v1/*` (183 unique
  `/api` routes in `backend/main.py`; the v1 surface covers studios,
  study/library, voice, sync, integrations, platforms, security,
  background jobs, alarms, workspaces, side-browser). Auth is
  Bearer-token on every route (401 without a token; owner-only
  routes 403 for non-owners; mutating routes 423 under Master Lock).
- **Pagination where lists exist:** `GET /api/v1/background-jobs`
  (`limit` + `offset`, capped at 200), `GET /api/v1/security/audit`
  (`limit` + `offset`), `GET /api/v1/sync/changes` (`limit`),
  `GET /api/v1/study/library/catalog` (bounded catalog).
- **Gaps, recorded honestly (not fixed in Phase 12 — they are API
  behaviour changes for the future mobile phase, not Phase 12
  scope):**
  - Legacy unversioned routes still exist alongside v1
    (`/api/memory`, `/api/personas`, `/api/agents`, `/api/voice`,
    `/api/workspaces` — the Plan 1 surface the PWA itself calls).
    A mobile client should use `/api/v1/*`; the legacy routes are
    kept for the existing PWA, not removed (v3 §0 rule 1: approved
    features are preserved).
  - `limit` without `offset` on the legacy list endpoints
    (`GET /api/memory`, `GET /api/memory/conversations`,
    `GET /api/memory/agent-tasks`, controller task list): a client
    can cap page size but cannot page through older items.
  - `GET /api/v1/sync/changes` takes `limit` but no `offset`.
  - Small fixed sets need no pagination and have none by design:
    integrations (8), personas (2), platforms (fixed list),
    API keys (per-owner, small).
- **Offline-first data:** the local SQLite store + sync change
  history + offline queue (`sync_queue`) + the Phase 12 persistent
  background-jobs queue are the data architecture a mobile client
  reuses: jobs created offline stay queued until reconnect, and the
  queue survives a restart (proven in
  `tests/test_phase12_background_jobs.py`).
- **No push-notification or background-sync service exists yet**
  (no FCM/APNs wiring, no mobile background-fetch). That is future
  mobile-phase work, not a Phase 12 gap in the shipped app.

### (c) PWA manifest + service worker — mobile install path

- Manifest `frontend/manifest.webmanifest`: `display: standalone`,
  `start_url: /`, `scope: /`, `orientation: portrait-primary`,
  `theme_color`/`background_color` `#0a1128`, icons 192×192 and
  512×512 PNG. Linked from `index.html`; the service worker
  registers `/sw.js` from `app.js`; `beforeinstallprompt` is
  captured and the install button shows only after a real prompt
  fires (Phase 10 verified).
- Service worker `frontend/sw.js` (`CACHE_VERSION
  unique-ai-shell-v1`): caches the app shell (`/`, `/app.js`,
  `/styles.css`, manifest, MapLibre vendor files, both icons);
  `/api/*` is network-first with an honest offline JSON error —
  never a fake success. The dashboard opens offline from cache
  (Phase 10 verified).
- **Installability checklist (not a real device install):**
  - [x] Manifest valid, standalone, icons 192 + 512
  - [x] Service worker registers and caches the shell
  - [x] Served over HTTPS in production (local dev is http://localhost)
  - [x] `beforeinstallprompt` handled; install affordance gated on a real prompt
  - [ ] **Maskable icon missing** — icons are `purpose: any` only;
    Android may letterbox the icon. Add a `purpose: maskable` icon
    in the future mobile phase.
  - [ ] No `screenshots` / `shortcuts` in the manifest (nice-to-have
    for install UI richness).
  - [ ] **Real-device install UNTESTED** — no Android/iOS device
    here. Chromebook PWA install itself needs his laptop (T-37).

## What is ready now

- The PWA is the mobile route today: installable, standalone,
  offline shell, responsive at 390px with zero overflow, chat and
  drawers working.
- The `/api/v1` surface, auth model, pagination on the new list
  endpoints, and the offline/persistent queue architecture are the
  foundation a native app builds on — no re-architecture needed.
- All state lives in the versioned SQLite/PostgreSQL schema
  (migration v4 in Phase 12), so a mobile client syncs against the
  same data, not a second store.

## What is deferred to the future mobile phase

1. Native Android/iOS apps (or a Capacitor/TWA wrapper decision).
2. Real-device install + testing (Android + iOS): install, launch,
   offline, push notifications, background sync, camera/mic
   permissions on-device.
3. Maskable icon, manifest screenshots/shortcuts.
4. `offset` pagination on the legacy list endpoints and
   `/api/v1/sync/changes` (or a documented decision that mobile
   clients use only the paginated v1 endpoints).
5. Push notifications (FCM/APNs) and mobile background-fetch.
6. A mobile-specific UI pass (touch targets audit, safe-area
   insets, bottom navigation) — the current UI is responsive but
   was designed desktop-first.
