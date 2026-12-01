# UNIQUE AI — Platforms (Master Plan 2 v3, Phase 10)

Phase 10 (§19 + §26 phase 10, T-1/T-26/T-37) — Windows, Chromebook
and other platform compatibility, on the corrected §19 order
(amendments §A — the user's ruling, Chromebook FIRST; v3 §19's
Web-first order is REJECTED).

Branch: `master-plan-2-phase10-other-platforms`. App version stays
**0.9.0** (no API version bump — the platforms surface is additive).

## 1. The corrected platform order

| # | Platform | Route | Status |
|---|---|---|---|
| 1 | Chromebook (PWA) | PWA in Chrome | **Supported — primary** |
| 2 | Web + PWA (any desktop browser) | PWA over HTTP | Supported |
| 3 | Windows 11 | Electron 35.7.5 | Supported build; **UNTESTED on a real device** |
| 4 | macOS | Electron 35.7.5 (unsigned .zip) | Supported build; **UNTESTED on a real Mac** |
| 4 | Linux | Electron 35.7.5 (AppImage / dir) | **Supported — verified here** |
| 5 | Windows 10 | System-Chrome light web | Light web — verified in a representative environment |
| 6 | Windows 8 / 8.1 | Light web | Light web — verified in a representative environment |
| 7 | Android / iOS | — | **Future stage — NOT shipped** |
| — | Windows 7 | — | **Fully excluded** |

Windows 7 is fully excluded by §19 — it appears in the matrix and
the API only so the answer is "excluded", never "unknown".
Chromebook PWA is the primary route; Crostini Electron is NOT
mandatory on the Chromebook. Windows 10 uses the system-Chrome
light web; Windows 8/8.1 is a light web version, never a heavy
Electron app. Mobile is API/UI/data mobile-ready from the start —
future stage, not shipped.

The live source of truth is `platforms/matrix.py` (served by
`GET /api/v1/platforms`); this document is the human-readable copy
of it. If they disagree, the code governs and this document is stale.

## 2. The platform surface (`/api/v1/platforms/*`)

All read-only; any signed-in user may read them. No mutation
endpoint exists, so there is nothing to lock.

| Endpoint | What it answers |
|---|---|
| `GET /api/v1/platforms` | All platforms in the corrected order, with status, route, install steps, browser floor and the honest verification state |
| `GET /api/v1/platforms/detect` | Detection from the User-Agent header, plus `?electron_platform=` / `?electron_version=` for the Electron build (the preload exposes `window.uniqueAI.platform`) |
| `GET /api/v1/platforms/{id}` | One platform in full (Windows 7 answers 200 `excluded`; unknown ids 404) |
| `GET /api/v1/platforms/{id}/sizes` | The T-26 five numbers (see §5) |
| `GET /api/v1/platforms/{id}/install` | Install guidance for one platform |
| `GET /api/v1/platforms/electron` | The Electron version record (see §4) |

Detection honesty: Windows NT 10.0 covers BOTH Windows 10 and
Windows 11 — the user-agent cannot tell them apart. Detection
returns the detection-only id `windows-10-11` with `ambiguity`
listing both and the guidance to check Settings → System → About.
It never guesses one of the two. (The Electron build on win32 IS
the Windows 11 build — Windows 10 uses light web, never Electron —
so `electron_platform=win32` maps to `windows-11` with high
confidence and says so.)

The PWA Platforms drawer (`frontend/app.js` `openPlatforms`, button
`#platformsBtn`) renders the same data: per-platform cards with
status, install steps, a T-26 size table on demand, and the UNTESTED
labels. It also shows this device's detection result and an install
button ONLY when the browser actually fired `beforeinstallprompt`
— otherwise it points at the browser menu. No fake install button
is ever shown.

## 3. Chromebook PWA (T-37) — the primary route

- Manifest (`frontend/manifest.webmanifest`): name UNIQUE AI,
  `display: standalone`, `start_url: /`, `scope: /`, real PNG icons
  192×192 and 512×512 (verified pixel sizes, not just filenames).
- Service worker (`frontend/sw.js`, cache `unique-ai-shell-v1`):
  cache-first app shell (`/`, `/app.js`, `/styles.css`, manifest,
  vendored MapLibre, both icons); network-first `/api/*` and
  `/health` with an honest HTTP 503 offline fallback — never a fake
  success.
- `beforeinstallprompt` is captured in `app.js` (never auto-fired —
  the user installs when THEY choose, from the Platforms drawer)
  and cleared on `appinstalled`. Browsers that never fire it
  (Firefox, Safari) get the menu route instead.
- **No Electron is required on the Chromebook** — stated in the
  drawer, in the matrix, and in the detection note.

Verified in this VM with headless Chromium (Playwright, live-check
script `~/workspace/.tmp-phase10-verify/live_check_phase10.py`,
27/27): manifest valid, service worker registers, app shell cached,
dashboard loads offline from cache after the server goes away.
Install on the user's real Chromebook is his eyes-on test (T-37) —
that part is still UNTESTED here, because there is no Chromebook
hardware in this VM.

## 4. Electron — version decision (amendments §E decision 7)

Decision 7: "Electron — 35 NOT final. Stable, suitable version to
be chosen after all required OS, security, performance and
compatibility tests."

**Decision (Phase 10, evidence-based): Electron 35.7.5 is ADOPTED
as the tested version for the Linux build** — it is the version
that actually launched under Xvfb and passed the 9/9 smoke suite
(sign-in, dashboard, chat round-trip, one agent call — see §6).
It is NOT declared final for Windows/macOS: those platforms need
their own on-device launch + smoke evidence on real hardware
(Phase 11) before any version is called final for them. No version
is pinned that was never tested — 35.7.5 is the version that was
installed and tested, and the pin stays `^35.0.0` so a patch update
can be adopted only after re-running the same evidence.

The record is served live by `GET /api/v1/platforms/electron`
(`platforms/electron.py` `ELECTRON_RECORD`).

### Build targets (`deployment/electron/package.json`)

| Target | Command | Result in this VM (2026-11-30) |
|---|---|---|
| Linux dir | `npm run pack` | ✅ Builds; 278.0 MB; launches under Xvfb, smoke 9/9 |
| Linux AppImage | `npm run dist` | ✅ Builds; 108.1 MB |
| Windows dir (`win-unpacked`) | `npx electron-builder --win dir` | ✅ Builds; 286.5 MB (real `UNIQUE AI.exe` + resources — shippable as a zip) |
| Windows NSIS installer | `npm run dist:win` | ❌ **Cannot be built here** — see below |
| macOS zip | `npm run dist:mac` | ✅ Builds; 103.6 MB full `UNIQUE AI.app` (contents verified); unsigned |
| macOS dmg | `npm run dist:mac` | ❌ **Cannot be built here** — see below |

### Why the NSIS installer cannot be built here (exact reasons)

electron-builder must RUN the 32-bit NSIS stub installer under Wine
to extract the uninstaller (`computeScriptAndSignUninstaller` —
`wineVm.exec(installerPath)`). Two Wine routes were tried, both
failed in this VM:

1. **System Wine:** `wine` was not installed (`spawn wine ENOENT`).
   `apt-get install wine64` succeeded, but the 32-bit half,
   `wine32:i386`, is uninstallable — `libpam-runtime:i386` has **no
   candidate** in the Ubuntu noble archives (`apt-cache policy
   libpam-runtime:i386` → `Candidate: (none)`), so the resolver
   refuses with "held broken packages". Without wine32, the `wine`
   wrapper refuses to run anything 32-bit.
2. **electron-builder's own Wine 11.0 toolset**
   (`"toolsets": {"wine": "1.0.1"}` in `package.json`, downloaded
   from electron-userland/electron-builder-binaries, checksum
   verified `d8cf9544…`): it downloads and runs, but it is a
   **64-bit-only** WoW64 bundle — it cannot run 32-bit PE, and the
   NSIS stub installer is PE32 (`failed to load …/ntdll.dll error
   c0000135`, `run_wineboot failed`).

The win-unpacked dir build IS the shippable Windows artifact until
the installer can be built: zip `dist/win-unpacked/` and run
`UNIQUE AI.exe`. Fix path: build the NSIS installer on Windows, or
on a Linux machine with working 32-bit Wine.

### Why the macOS .dmg cannot be built here (exact reason)

The `.zip` target builds fine on Linux, but the `.dmg` step needs
macOS-only tools: `spawn sips ENOENT` (`sips` does not exist on
Linux; `hdiutil` is the same story). A signed/notarised .dmg would
additionally need macOS + an Apple Developer identity. Fix path:
build the .dmg on a Mac. The unsigned .zip is the shippable macOS
artifact until then.

### Defect found and fixed in Phase 10 — the packaged app could not start

The Linux build launched under Xvfb in Plan 1 — but the packaged
`dist/` in the repo was stale from Plan 1 days, and the
electron-builder `files` filter had never been updated for the
packages Phases 2–9 added. The Phase 10 rebuild failed at startup
with:

```
ModuleNotFoundError: No module named 'controller'
```

`backend/main.py` imports `controller`, `providers`, `studios`
and `cloud` at startup, and none of them were in the filter — so
**every packaged build was dead on arrival** (the backend child
process exited code 1 before `/health` ever answered). Fix:
`controller/**/*`, `providers/**/*`, `studios/**/*`, `cloud/**/*`
added to the filter (plus `platforms/**/*`, added for Phase 10
itself). All artifacts in `dist/` were rebuilt afterwards (Linux
dir + AppImage, win-unpacked, mac zip) and the Linux build was
re-launched: 9/9 smoke green. Regression test:
`tests/test_phase10_other_platforms.py::test_electron_files_cover_every_package_main_imports`
— it parses the packages `backend/main.py` imports and asserts
each one is in the filter, so the filter can never silently go
stale again.

Note the preload change in the same fix round: `preload.js` now
exposes exactly two read-only strings via `contextBridge` —
`window.uniqueAI.platform` (`process.platform`) and
`window.uniqueAI.electronVersion` — so the dashboard can report
the Electron environment to `/api/v1/platforms/detect`. No file,
shell or Node access is bridged; contextIsolation + sandbox stay on.

## 5. Sizes (T-26) — measured 2026-11-30, this VM

Five numbers per platform, each with a status: `measured` (weighed
on disk here), `documented` (a size the code itself states but that
was not downloaded here), `untested` (no measurement exists here),
`not-applicable` (the platform has no package of that kind).
`GET /api/v1/platforms/{id}/sizes` serves them; `platforms/sizes.py`
is the measuring code. A failed NSIS run leaves a 161 KB stub
installer exe — the measurer ignores `.exe` files under 10 MB so a
stub can never be reported as a measured installer.

| Piece | Size | Status |
|---|---|---|
| PWA download / installed shell (`frontend/`) | 1.2 MB | measured |
| Linux installed base (`dist/linux-unpacked`) | 278.0 MB | measured |
| Linux AppImage (`UNIQUE AI-1.0.0.AppImage`) | 108.1 MB | measured |
| Windows unpacked (`dist/win-unpacked`) | 286.5 MB | measured |
| macOS zip (`UNIQUE AI-1.0.0-mac.zip`) | 103.6 MB | measured |
| Electron `node_modules` (build-time only) | 348.6 MB | measured |
| Repo checkout (with all `dist/` builds) | 2.1 GB | measured |
| Optional voice models (Whisper `base` ~145 MB) | ~145 MB | documented (`voice/stt.py`), NOT downloaded here |
| Full offline models | — | untested (no model packs downloaded in this VM) |
| Post-update storage | — | untested (no update cycle run on any build here) |
| Windows 11 installed size | — | untested (needs a real Windows 11 install) |
| macOS installed size | — | untested (needs a real Mac install) |
| Windows 11 download package (NSIS) | — | untested (installer cannot be built here — see §4) |

Sizes above are apparent sizes (bytes). `du -sh` on-disk figures read slightly higher because of block allocation (repo 2.2G, Electron `node_modules` 370M) — same files, different accounting.

The §21 <1 GB base-install target is a TARGET, not a guarantee
(amendments §C V3-4 — still awaiting the user's confirmation as a
hard gate). No feature is cut to hit it. The measured Linux base
(278.0 MB) is under 1 GB. The full install (repo + venv + Chromium
+ models + Electron app, ~2.3 GB) is NOT the base app and is
reported separately so the two are never confused.

## 6. Live checks (this VM, 2026-11-30)

- **Light-web + PWA (headless Chromium, Playwright): 27/27**
  (`live_check_phase10.py` → `live-check.log`): login view,
  manifest, service-worker registration + app-shell cache, owner
  registration + login via UI, 7 agent cards, chat round-trip
  ("Paris"), NOVA workspace drawer + `GET /api/v1/agents/NOVA`,
  Platforms drawer (Chromebook-first, no-Electron, Win 7 excluded,
  all platforms, UNTESTED label, T-26 size table), install
  affordance honest (menu route shown — headless Chromium does not
  fire `beforeinstallprompt`), offline shell loads from cache,
  zero local page errors / failed local requests, mobile 390px: no
  horizontal overflow, Platforms drawer opens. (External map tiles
  fail in this VM — no external network route — and are excluded
  from the local-error counts; the map degrades gracefully.)
- **Electron Linux launch (Xvfb): 9/9**
  (`electron_launch_check.py` → `electron-launch-check.log`):
  process alive, backend port, window loaded dashboard, /health,
  register (201), login (200), platforms surface, agent call,
  chat round-trip (Paris). (Needs `--no-sandbox` only because this
  VM runs as root; the shipped app runs sandboxed on a normal
  user account.)
- **Defects found live and fixed in this phase** (see §7).

## 7. Defects found and fixed in Phase 10

1. **Packaged app could not start (real defect, would have blocked
   every desktop install):** `ModuleNotFoundError: No module named
   'controller'` — the electron-builder files filter was missing
   `controller`, `providers`, `studios`, `cloud`. Fixed (§4) + all
   artifacts rebuilt + regression test added. The Linux launch went
   from "backend exits code 1, window never loads" to 9/9 green.
2. **Top bar unusable on a phone (real defect, found live at
   390px):** `.topbar` had no `flex-wrap`, so ~20 buttons ran off
   the side of the screen in one long row and buttons past the
   viewport edge could not be tapped (Playwright: other buttons
   intercepted pointer events). Fixed: `flex-wrap: wrap` + tighter
   spacing under 640px.
3. **Dashboard 35px wider than a phone viewport (real defect, found
   live at 390px):** grid items default to `min-width: auto`
   (content min-content), letting one wide child force the
   single-column layout past the viewport; plus the map search row
   (input + two buttons) overflowed by 20px. Fixed: `.dashboard >
   * { min-width: 0; }`, `.map-search { flex-wrap: wrap; }`,
   `.map-search input { min-width: 0; }`. Re-measured: 0px overflow
   at 390px. (MapLibre city-label markers outside the visible map
   extend past the viewport in `getBoundingClientRect`, but they
   live inside the map's clipped container and do not add to
   document scroll width — not a defect.)
4. **Live-check script bugs (script only, not the app):** the
   offline-phase failures (alarms poll + resource loads while
   offline) were counted as desktop failures — cleared after the
   offline window, since the offline behaviour is asserted by its
   own check; external tile failures excluded from local-error
   counts; the "untested" check's detail text fixed.

## 8. Honest limits / open items

- **UNTESTED on real hardware:** Windows 11 (no Windows hardware),
  macOS (no Mac), Windows 10 / 8/8.1 devices (representative
  Chromium environment only), the user's real Chromebook (T-37
  install — his eyes-on test). Per T-1's own method these are
  marked UNTESTED, never passed.
- **NSIS installer:** cannot be built in this VM (§4). The
  win-unpacked zip is the shippable Windows artifact.
- **macOS .dmg:** cannot be built in this VM (§4). The unsigned
  .zip is the shippable macOS artifact; a signed .dmg needs a Mac +
  an Apple Developer identity.
- **No live Postgres/Neon** (no account exists); no live Gemini (no
  key; mock provider only); voice models not downloaded here
  (Whisper `base` ~145 MB is documented, not measured).
- **Mobile:** future stage. The responsive layout (viewport meta,
  small-screen media queries, wrapping top bar, 0px overflow at
  390px), versioned `/api/v1` API and per-user data model are
  mobile-ready — but no mobile app is built or installed anywhere.
- **Electron version:** 35.7.5 adopted for the Linux build only
  (§4). Windows/macOS finality needs on-device evidence (Phase 11).
