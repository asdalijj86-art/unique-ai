# deployment/ — Packaging & installation (Master Plan 1, Phase 14)

## Electron desktop app

`deployment/electron/` is the real desktop application:

- `main.js` — Electron main process: starts the Python/FastAPI
  backend as a child process (finds Python via `UNIQUE_AI_PYTHON`,
  else a `.venv/bin/python` found by walking up from the app, else
  `python3`), waits for `/health`, opens the dashboard in an app
  window, stops the backend when the window closes. No secrets in
  the wrapper — the backend reads its env itself.
- `preload.js` — deliberately empty: the dashboard needs no Node
  APIs (context isolation + sandbox stay on).
- `package.json` — Electron 35 + electron-builder 26. `npm run
  pack` builds `dist/linux-unpacked/`; `npm run dist` builds an
  AppImage. asar is OFF on purpose — Python cannot import code from
  inside an asar archive, so the Python source ships as plain files
  under `resources/app/`.
- `build.sh` — one-command build (`npm install` + `npm run pack`).
- `start-desktop.sh` — the desktop-like fallback when Electron is
  unavailable: starts the backend and opens Chrome in `--app` mode.

## Measured sizes (2026-11-30, this VM — Phase 10 re-measured)

| Piece | Size |
|---|---|
| Electron `node_modules` (build-time) | 348.6 MB (apparent size) |
| Packaged app `dist/linux-unpacked/` | 278 MB (Electron ~180 MB + app source ~88 MB + vendored MapLibre) |
| Linux AppImage (`UNIQUE AI-1.0.0.AppImage`) | 108 MB |
| Windows unpacked (`dist/win-unpacked/`) | 287 MB |
| macOS zip (`UNIQUE AI-1.0.0-mac.zip`, full `.app`) | 104 MB |
| PWA app shell (`frontend/`) | 1.2 MB |
| Full install (repo + venv + Chromium + models + Electron app) | ~2.3 GB |

The packaged app does **not** bundle Python or the venv: it starts
the backend with the Python it finds (see `main.js`), so install
the backend first per `documentation/installation.md` §3–§4, or set
`UNIQUE_AI_PYTHON`. The database and workspace profiles live
outside the package, so rebuilding never wipes user data.

## Build targets (Phase 10 — v3 §19)

`package.json` now builds all three desktop OSes: Linux dir +
AppImage, Windows 11 NSIS (+ `win-unpacked` dir), macOS dmg + zip
(unsigned). Electron **35.7.5** is adopted as the tested version
for the Linux build only (amendments §E decision 7 — see
`documentation/platforms.md` §4 for the decision + evidence).

Build results in this VM (2026-11-30): Linux dir + AppImage ✅,
win-unpacked dir ✅, mac .zip ✅ — all rebuilt after the
files-filter fix below. **NSIS installer ❌ cannot be built here**
(electron-builder must run the 32-bit NSIS stub under Wine; system
wine32:i386 is uninstallable in Ubuntu noble and the bundled Wine
11.0 x86_64 toolset cannot run 32-bit PE). **macOS .dmg ❌ cannot be
built here** (`spawn sips ENOENT` — macOS-only tool). Exact errors
and fix paths: `documentation/platforms.md` §4.

## Launch proof (this VM — Phase 10, 2026-11-30)

The packaged Linux app was launched under Xvfb with a throwaway
database: it started the backend, the window loaded the dashboard,
and the smoke suite was 9/9 green (register, login, chat
round-trip, one agent call, platforms surface). Launch check:
`~/workspace/.tmp-phase10-verify/electron_launch_check.py`
(`electron-launch-check.log`). Running it on his Chromebook is
UNTESTED here — that is his eyes-on test.

**Defect fixed in Phase 10:** the packaged build could NOT start
its backend at all — `ModuleNotFoundError: No module named
'controller'` — because the `files` filter had never been updated
for the `controller`, `providers`, `studios` and `cloud` packages
Phases 2–9 added (plus `platforms/` for Phase 10 itself). All four
are now in the filter, all artifacts were rebuilt, and
`tests/test_phase10_other_platforms.py::test_electron_files_cover_every_package_main_imports`
parses `backend/main.py`'s imports and asserts each package is
packaged, so the filter can never silently go stale again.

## Laptop fit

His Linux container is 10 GB total, 838 MB free (Nov 2026) — the
full install does **not** fit without freeing space first. See
`documentation/installation.md` §10 for the honest numbers and what
to trim (share system Chrome, lazy voice models, skip the Electron
build, delete the old app's dead `node_modules/`).
