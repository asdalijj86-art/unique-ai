# frontend/ — Desktop dashboard (Master Plan 1, Phase 9)

The premium desktop dashboard (plan §6): top bar, left chat panel, CENTER
world-map panel, right system panel, bottom agent bar — plus animated
UNIQUE + UNICA avatars.

## Stack

Plain HTML + CSS + JavaScript — no framework, no build step, no npm, no
`dist/` directory. The FastAPI backend serves the three files directly
(`GET /`, `/app.js`, `/styles.css` as explicit file routes in
`backend/main.py`, deliberately NOT a `StaticFiles` mount, so unknown
`/api` paths still return a real 404).

Why not React + TypeScript (the plan §13 recommendation)? A zero-build
dashboard runs identically in this VM and on the user's 10 GB Chromebook
container with no toolchain to install and no client bundle that can go
stale (the stale-dist trap: installing a package does not rebuild the
client). Electron packaging in Phase 14 wraps these same static files,
so nothing built here is thrown away. See `documentation/dashboard.md`
for the full justification.

## Files

- `index.html` — layout: top bar, left / center / right panels, bottom
  agent bar, login view, slide-over drawer. The CENTER panel holds the
  real interactive world map (Phase 10): city search box + results list,
  `#map` container, selected-city info panel, Reset view / Clear marker
  buttons.
- `styles.css` — dark navy theme, electric blue + violet accents, subtle
  gold details; avatar breathing/speaking animations; `.map`,
  `.map-search`, `.map-results`, `.map-info` styles.
- `app.js` — all wiring. Every control calls a real backend endpoint
  (`/api/brain/chat`, `/api/personas`, `/api/memory/conversations`,
  `/api/agents`, `/api/workspaces/*`, `/api/system/*`). The map module
  (Phase 10) initialises MapLibre, searches Nominatim (debounced, max
  1 req/sec), flies to results, drops a gold marker and fills the info
  panel with only the fields Nominatim returns.
- `vendor/maplibre-gl.js` + `vendor/maplibre-gl.css` — MapLibre GL JS
  5.7.0 vendored locally (from
  https://unpkg.com/maplibre-gl@5.7.0/dist/), served as explicit routes
  `GET /vendor/maplibre-gl.js` and `GET /vendor/maplibre-gl.css`. No CDN
  is loaded at runtime. See `documentation/map.md`.
- `manifest.webmanifest` + `sw.js` + `icons/icon-192.png` +
  `icons/icon-512.png` — the Phase 3 PWA (Master Plan 2 v3, reordered
  phase 3, Chromebook-first): standalone display, navy theme, real
  PNG icons drawn programmatically, service worker caching the app
  shell (`unique-ai-shell-v1`) with a network-first `/api/*` and an
  honest 503 offline fallback. Served as explicit routes
  (`/manifest.webmanifest`, `/sw.js` from the root so its scope covers
  the app, `/icons/icon-*.png`). Registered from `app.js`
  (`navigator.serviceWorker.register("/sw.js")`). See
  `documentation/web-pwa.md` for install steps, the screen→endpoint
  map, offline behaviour and honest limits.

## Honest limits (by design, not by accident)

- The CENTER panel is the real MapLibre interactive world map (Phase
  10): OpenStreetMap raster tiles, Nominatim city search, zoom/pan,
  markers, selected-city info. Tiles and geocoding need internet; with
  no connection the panel says so plainly instead of faking a map.
  See `documentation/map.md`.
- The LEFT panel has a real voice-conversation panel (Phase 11):
  “Start talking” opens the microphone (`getUserMedia`, 16 kHz PCM
  over `/ws/voice`), the state line shows idle / listening /
  speaking / reconnecting, the transcript line shows the live
  transcript, and “Stop speaking” interrupts the reply (barge-in).
  The voice-settings drawer shows the real provider status from
  `GET /api/voice/status` with working speed/volume/pitch sliders
  per persona and a test-voice button. See `documentation/voice.md`.
  Microphone capture and hearing audio are UNTESTED in this VM (no
  mic/speakers); the socket flow is proven with pre-recorded audio.

- The TOP BAR has a real Integrations panel (Phase 12): an
  “Integrations” button opens a drawer with one card per service
  (WhatsApp, Facebook, Instagram, TikTok, YouTube, Gmail, Drive,
  Calendar) showing the honest status badge, the credentials each
  needs, a “Test connection” button with the real result, read/search
  controls, and draft → confirm controls for every send/publish/
  delete. With no credentials configured all eight honestly report
  “needs-credentials”. See `documentation/integrations.md`.

- The TOP BAR has a real Security panel (Phase 13): a “Security”
  button opens a drawer with the Master Lock button + state, the
  recent audit trail, full backup download / restore controls
  (merge/replace + confirmation), the 7-agent permissions matrix
  (6 permissions each), and the biometric status line — which reports
  what this browser can actually do
  (`PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable()`).
  While the Master Lock is on, a red banner spans the top of the
  dashboard with an Unlock button. See `documentation/security.md`.
  Live biometric verification on a real device is UNTESTED in this VM
  (no authenticator hardware); the ceremony code is unit-tested with
  real P-256 keys.

- The TOP BAR has real Phase 3 screens (Master Plan 2 v3, reordered
  phase 3): **Cloud** (free-tier providers, honest "no true 24/7",
  wake check), **Sync** (change history, conflict resolve, restore
  the losing version, offline queue + drain), **Sessions** (per-device
  sessions/devices, revoke one session or one device), **Account**
  (two-step deletion with password re-auth at both steps + cancel),
  and an **Offline** pill (browser state + API reachability + queued
  count) that lists what is unavailable offline. The home screen
  shows a "Cloud — free tier" block from `GET /api/v1/status`.
  Screens whose backend belongs to a later phase say so plainly
  (Settings → "Not yet built — honest list"): agents/Controller
  (Phase 5), wake word + alarm (Phase 7), studios + Study Studio
  (Phase 8), integration actions beyond drafts (Phase 9). See
  `documentation/web-pwa.md`.

## Run it

```bash
.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Then open http://127.0.0.1:8000 — sign in with the owner account (or
create it from the login screen on first run).
