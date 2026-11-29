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

## Measured sizes (2026-11-29, this VM)

| Piece | Size |
|---|---|
| Electron `node_modules` (build-time) | 370 MB |
| Packaged app `dist/linux-unpacked/` | 278 MB (Electron ~180 MB + app source ~88 MB + vendored MapLibre) |
| Full install (repo + venv + Chromium + models + Electron app) | ~2.3 GB |

The packaged app does **not** bundle Python or the venv: it starts
the backend with the Python it finds (see `main.js`), so install
the backend first per `documentation/installation.md` §3–§4, or set
`UNIQUE_AI_PYTHON`. The database and workspace profiles live
outside the package, so rebuilding never wipes user data.

## Launch proof (this VM, 2026-11-29)

The packaged app was launched under Xvfb with a throwaway database:
it started the backend (found the checkout venv by walking up from
`resources/app`), the window loaded the dashboard, and `/health`
answered `{"status":"ok","database":"ok"}`. See the Phase 14 report
for the exact log lines. Running it on his Chromebook is UNTESTED
here — that is his eyes-on test.

## Laptop fit

His Linux container is 10 GB total, 838 MB free (Nov 2026) — the
full install does **not** fit without freeing space first. See
`documentation/installation.md` §10 for the honest numbers and what
to trim (share system Chrome, lazy voice models, skip the Electron
build, delete the old app's dead `node_modules/`).
