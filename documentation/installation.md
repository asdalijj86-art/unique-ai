# Installation — UNIQUE AI (Master Plan 1, Phase 14)

How to install the finished desktop application from scratch, on a
Linux machine. These steps were **tested end to end on a clean
checkout** (2026-11-29, this VM — see "Clean-install test" at the
bottom); they are not a guess.

There are two ways to run the app:

- **A. Electron desktop app (recommended)** — the real desktop
  application: an app window that starts the backend itself.
  Build it once with `deployment/electron/` (see §5).
- **B. Backend + browser** — the same app, started by hand and opened
  in Chrome/Firefox. Same features, no app window. Use this if the
  Electron build cannot run on the machine.

Both run the same Python backend and the same dashboard; the choice
is only about the window.

## 1. Requirements

| Need | Version / note |
|---|---|
| Linux (64-bit) | Tested on this VM (Ubuntu-based) and on the user's Chromebook Linux container (Debian-based). Windows/macOS packages are BUILT on Linux in Phase 10 (win-unpacked dir, mac .zip — see §5 and `documentation/platforms.md`); launching them on real Windows/macOS hardware is still UNTESTED, and the Windows NSIS installer + macOS .dmg cannot be built on Linux at all (exact reasons in `documentation/platforms.md` §4). |
| Python | **3.12** (tested with 3.12.3). 3.11+ probably works; 3.12 is what the tests run on. |
| git | Any recent version. |
| Node.js + npm | **Only for the Electron app** (Option A). Node 20+ (tested with v24.22.1, npm 10.9.4). Not needed for Option B. |
| Disk space | See the honest fit check in §6 — the full install is ~2.3 GB with every model and both Chromiums. The minimum working install is ~700 MB. |
| Internet | For the first install (packages, Chromium, voice models) and for the map tiles / geocoder at runtime. The app itself runs on `127.0.0.1` — nothing is exposed on the network. |
| No microphone / camera / speakers needed | To install and to chat by typing. Live voice (speaking, hearing TTS, wake word) needs them and is tested on the laptop — see §7. |

## 2. Get the code

```bash
git clone <repo-url> unique-ai
cd unique-ai
git checkout master-plan-1
```

(If you already have the repo, `git pull` on branch `master-plan-1`
and confirm `git log --oneline -1` shows the Phase 14 commit. Never
work on `main` — it is the old app and is untouched by this project.)

## 3. Secret key (required) + environment file

```bash
cp .env.example .env
```

Generate the secret key — this encrypts stored API keys and the
full-app backups. **Without it, encrypted secrets and encrypted
backups refuse to work; the app will not silently store them in
plaintext.**

```bash
.venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

…but the venv does not exist yet, so use the system Python first
(`cryptography` may not be installed system-wide — if that command
fails, generate the key after step 4 with `.venv/bin/python`
instead). Paste the printed key into `.env`:

```
UNIQUE_AI_SECRET_KEY=<the printed key>
```

`.env` is gitignored — never commit it, never paste the key in chat.
Everything else in `.env.example` has a working default; see
`documentation/configuration.md` for the full list.

## 4. Python environment + dependencies

```bash
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r backend/requirements.txt
```

This installs FastAPI, uvicorn, SQLAlchemy, Playwright (Python),
faster-whisper (STT), Piper TTS, Edge TTS, `cryptography`, `argon2-cffi`
and the test tools. It takes a few minutes the first time.

Create the SQLite database:

```bash
.venv/bin/python -m database.init_db
```

This creates `database/unique_ai.db` (gitignored — it holds user data
and must never be committed).

## 5. Browser workspaces (Playwright + Chromium)

Each of the seven agents gets its own real Chromium profile
(`~/.unique-ai/workspaces/<AGENT>` by default).

```bash
.venv/bin/python -m playwright install chromium
```

**Known VM quirk (this VM only):** the stock `playwright install`
downloader FAILS in this VM (the download is blocked) and, worse,
re-running it **deletes** a manually installed Chromium. The working
route here was a manual download + extract — the exact commands are
in `documentation/workspaces.md` ("Chromium download in this VM").
On a normal machine (including the laptop) the stock command above
should just work; only use the manual route if it fails.

**Saving 858 MB on a tight disk:** if the machine already has Google
Chrome installed, the workspaces can run in that instead of
Playwright's bundled Chromium — set
`UNIQUE_AI_CHROMIUM_EXECUTABLE=/usr/bin/google-chrome` (or wherever
Chrome lives) in `.env`. See `documentation/configuration.md` and
the fit check in §6.

## 6. Start the app

### Option A — Electron desktop app (recommended)

```bash
cd deployment/electron
npm install          # installs Electron 35 + electron-builder (dev only)
npm run pack         # builds dist/linux-unpacked/ (~278 MB)
./dist/linux-unpacked/unique-ai --no-sandbox
```

The app window opens and starts the backend itself (it picks a free
`127.0.0.1` port, waits for `/health`, then loads the dashboard).
Close the window and the backend stops with it.

To build a distributable file instead of a folder:

```bash
npm run dist         # builds dist/UNIQUE AI-1.0.0.AppImage (~108 MB)
```

For the other platforms (Phase 10, v3 §19 — full detail in
`documentation/platforms.md`):

```bash
npx electron-builder --win dir   # dist/win-unpacked/ (~287 MB) — the shippable Windows build
npm run dist:win                 # NSIS installer — CANNOT be built on Linux (needs 32-bit Wine; see platforms.md §4)
npm run dist:mac                 # dist/UNIQUE AI-1.0.0-mac.zip (~104 MB, full .app, unsigned)
                                 # the .dmg in the same command CANNOT be built on Linux (needs macOS-only sips/hdiutil)
```

The Windows and macOS packages are UNTESTED on real devices (no
Windows/macOS hardware in this VM) — the win-unpacked and mac .zip
artifacts are real builds whose contents were verified, but launching
them on their target OS is still to be done on real hardware. The
Chromebook route needs no Electron at all: install the PWA from
Chrome (menu → "Install UNIQUE AI"); Windows 10 and 8/8.1 use the
system-Chrome light web. Per-platform status, install guidance and
sizes live in the app itself: the Platforms drawer (top-bar
"Platforms" button) or `GET /api/v1/platforms`.

Notes:

- The packaged app does **not** bundle Python. It starts the backend
  with the Python it finds: `UNIQUE_AI_PYTHON` if set, else
  `<app-root>/.venv/bin/python`, else `python3` on PATH. So install
  steps 3–4 first (in the same checkout the package was built from),
  or point `UNIQUE_AI_PYTHON` at a venv that has the dependencies.
  The packaged `resources/app/` holds the Python source
  (`backend/`, `frontend/`, …) — asar is OFF on purpose, because
  Python cannot import code from inside an asar archive.
- The database and workspace profiles live **outside** the package
  (`database/unique_ai.db` in the checkout, `~/.unique-ai/…`), so
  rebuilding the package never wipes user data.
- `--no-sandbox` is needed when running as root or in containers
  without user namespaces (this VM, ChromeOS Linux). On a normal
  desktop login it can be omitted.

### Option B — backend + browser (no Electron)

```bash
.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Then open http://127.0.0.1:8000/ in Chrome (or Firefox — the map and
voice features are tested in Chromium; other browsers are untested).

Or use the desktop-like window script, which starts the backend and
opens Chrome in app mode (a window with no browser chrome — the
closest equivalent when Electron is unavailable):

```bash
deployment/electron/start-desktop.sh
```

(It uses `google-chrome --app=http://127.0.0.1:8000`; set
`UNIQUE_AI_PORT` to change the port, `CHROME_BIN` to point at a
different Chrome binary.)

## 7. First run — register the owner

The first account registered **is the owner** (the only account that
can change security settings). Register it once, then log in:

```bash
curl http://127.0.0.1:8000/health
# {"status":"ok","database":"ok"}

curl -X POST http://127.0.0.1:8000/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{"username":"owner","password":"Password123"}'
# → 201, the owner user

curl -X POST http://127.0.0.1:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"owner","password":"Password123"}'
# → {"token":"...","token_type":"bearer","user":{...}}
```

Or do it in the dashboard: open the app, the login view has a
register form. Password rules: minimum 8 characters, at least one
letter and one digit (hashed with argon2id; scrypt fallback if
argon2-cffi is missing — see `documentation/security.md`).

Then: chat with UNICA (the default persona) or UNIQUE, click an
agent card to open its live workspace, search a city on the map, and
take a backup (Security → Backup & restore) — see
`documentation/backup-recovery.md`.

## 8. Run the tests

```bash
.venv/bin/python -m pytest tests/ -q
```

Expect **333 passed** (329 from Phases 2–13 + 4 new in Phase 14:
the full user-journey test, the old-Node-app-is-gone test, the
Chromium-executable override test, and the Edge-handshake-timeout
test). The run takes ~9–13 minutes —
most of it is the live voice round-trips (Piper + Whisper) and the
live browser tests. If `/tmp` is a small tmpfs (512 MB in this VM),
set `TMPDIR` to a disk-backed directory first
(`export TMPDIR=$HOME/.pytest-tmp`) — the workspace tests create
throwaway browser profiles there and a full `/tmp` fails them with
"database or disk is full", which is an environment failure, not a
code failure.

End-to-end verification (live server + real browser render, every
phase's headline behaviour):

```bash
.venv/bin/python scripts/verify_final.py
```

Expect **55/55 checks passed** and two screenshots in
`/tmp/phase14-verify/` (`dashboard-map.png`, `dashboard-locked.png`).
Run it twice — the builder's double check.

## 9. What was removed (Phase 14 cleanup)

The old Node/Express app is gone from this branch, by the plan's
order to work only per Master Plan 1:

- `server/` — the old Express backend (25 tracked files) + its
  `node_modules/` (86 MB) and built `dist/` (14 MB). Nothing in the
  new Python code imported it. Its code is preserved on branch
  `stonic-feel-phase1` and in the untouched safety backup
  `~/workspace/unique-ai-backups/tools-version-2026-10-31/server/`.
  The old server's user-data snapshot (`server/data/`:
  `users.json`, `sessions.json`, `security.log` — a Nov 28 copy; the
  live data is on the laptop) was copied to
  `~/workspace/unique-ai-old-server-data/` before removal.
- `scripts/*.mjs` (25 files) — old-app unit tests that referenced the
  deleted `client/src/...` paths; they would all fail if run.
  The Python verify scripts (`scripts/verify_*.py`) stay.
- `security-selftest.mjs` — self-test for the old server.
- Root `package.json` — its scripts (`dev:server`, `start`) only
  ran the old server. Electron has its own `package.json` in
  `deployment/electron/`.
- `client/` had already been removed in Phase 9.

**Kept, with a fix:** `extension/` (Chrome companion extension —
global push-to-talk + floating dot). It makes no API calls to any
server, so it works with the new dashboard unchanged; its local URL
was updated from `localhost:5000` (old server) to `localhost:8000`
(new backend default). Its "live" button still opens the old Render
web app — that site runs the pre-Master-Plan-1 app, not this build
(see `extension/README.md`).

## 10. Laptop fit check — does it fit on his Chromebook?

**Honest answer: not as-is.** His Linux container is 10 GB total
and was **92% full / 838 MB free** in Nov 2026. Measured sizes on
2026-11-29 (this VM):

| Piece | Size | Needed when |
|---|---|---|
| Repo source (no venv, no node_modules) | 88 MB | always |
| Python venv (`.venv`) | 648 MB | always (Playwright 128 MB, ctranslate2 83 MB, onnxruntime 78 MB, `av` 115 MB, numpy 65 MB dominate — voice + browser libs, not dev tools) |
| Playwright Chromium (full + headless shell) | 858 MB | only if workspaces use the bundled Chromium |
| Piper TTS voices (2 Urdu voices) | 123 MB | on first voice use (lazy download) |
| Whisper STT models (`base` + `tiny`) | 216 MB | on first voice use (lazy download) |
| Electron `node_modules` (build-time only) | 370 MB | only while building the package |
| Packaged Electron app (`dist/linux-unpacked`) | 278 MB | only for Option A |
| **Full install, everything** | **~2.3 GB** | — |
| **Minimum working install** (repo + venv, no Chromium, no models, browser option) | **~736 MB** | still just under the 838 MB free — and leaves almost nothing spare |

What to trim, in order:

1. **Share the system Chrome** (`UNIQUE_AI_CHROMIUM_EXECUTABLE`) —
   saves the whole 858 MB Chromium download. The laptop has Chrome.
2. **Lazy voice models** — Piper (65 MB/voice) and Whisper `base`
   (~145 MB) download only on first voice use; skip voice and they
   cost 0. `UNIQUE_AI_WHISPER_MODEL=tiny` is smaller but measurably
   worse on Urdu (see `documentation/voice.md`).
3. **Skip the Electron build on the laptop** — use Option B
   (backend + `start-desktop.sh`), saving the 370 MB build tools +
   278 MB package. Or build the package once here and copy only the
   278 MB `dist/` over.
4. **Free space first** — the old app's `client/node_modules/`
   (~616 MB) and `server/node_modules/` (86 MB) on his laptop are
   dead weight now that the old app is removed from this branch;
   deleting them frees ~700 MB, which is what makes the install fit.

**Verdict:** with trims 1 + 2 + 4 the install fits comfortably
(~800 MB used, ~700 MB freed). Without freeing space first, even
the minimum install does not fit in 838 MB free with any margin.
Do not install on the laptop until that space is freed.

## 11. Clean-install test (proof these instructions work)

2026-11-29, this VM — followed this file end to end on a fresh
clone of commit `2f018fe0` (branch `master-plan-1`) in
`~/tmp-phase14-clean` (home disk, not `/tmp` — `/tmp` is a 512 MB
tmpfs and a venv does not fit in it). Every step's outcome:

| Step | Outcome |
|---|---|
| `git clone` + `git checkout master-plan-1` | OK — HEAD `2f018fe0`; `server/` absent (removed in Phase 14) |
| `cp .env.example .env` + secret key | OK — key generated with the **venv** Python (system Python has no `cryptography`, exactly as §3 warns) and pasted into `.env` |
| `python3 -m venv .venv` + `pip install -r backend/requirements.txt` | OK — exit 0 |
| `python -m database.init_db` | OK — "Database initialised: sqlite:///./database/unique_ai.db" (155,648-byte DB) |
| `uvicorn … --port 8131`, `GET /health` | OK — `{"status":"ok","database":"ok"}` |
| Register owner | OK — 201 |
| Login + `GET /api/auth/me` | OK — 64-char token, `is_owner: true` |
| Chat "What is the capital of France?" | OK — mock-labelled Paris answer |
| `GET /api/security/backup` | OK — `unique-ai-full-backup`, `encrypted: true`, has an id |
| Dashboard `GET /` + `GET /app.js` | OK — both 200 |
| Stock `python -m playwright install chromium` | **Failed as documented** — timed out after 120 s (RC 124, hung downloading ffmpeg from `playwright-akamai.azureedge.net`); this is the known VM quirk in §5 / `documentation/workspaces.md`. It was **not** re-run (it deletes manual extracts). The clean venv then used the existing manually installed Chromium in `~/.cache/ms-playwright`: NOVA navigate to `example.com` → `ready`, title "Example Domain" |
| Fast tests in the clean checkout (`test_phase14_journey.py` + Chromium-override test) | OK — 3 passed |
| Server stopped, port closed; scratch copy removed | OK |

Nothing in this section was written from memory — each line is the
observed result of running the step.

## 12. Troubleshooting

- **`/health` refuses connection** — the backend is not running or
  bound elsewhere: check `UNIQUE_AI_HOST`/`UNIQUE_AI_PORT` in `.env`
  and that no other process holds the port (`ss -ltnp | grep 8000`).
- **`UNIQUE_AI_SECRET_KEY` errors on backup/encrypt** — the key is
  missing or malformed: regenerate per §3. Backups made while the
  key was unset are plaintext (`"encrypted": false`) — see
  `documentation/backup-recovery.md`.
- **Playwright `Executable doesn't exist`** — Chromium was never
  installed (§5) or a manual install was deleted by re-running
  `playwright install` (see `documentation/workspaces.md`).
- **Voice synthesis 502 "fallback unavailable: no API key"** — the
  Gemini fallback has no key and Edge TTS is blocked from this
  network; Piper (local) should have answered instead. If Piper's
  model download failed, check internet access to Hugging Face.
- **Map tiles don't load** — the dashboard needs internet for
  `tile.openstreetmap.org` + Nominatim; the vendored MapLibre JS/CSS
  are local. Offline, the map panel shows an error, not a fake map.
- **Tests fail with "database or disk is full"** — `/tmp` is full
  (see §8: set `TMPDIR` to a disk-backed directory).
- **Electron window is blank / backend never answers** — run the
  backend by hand (Option B) and read its log; the Electron main
  process prints `[backend] …` lines to its own stdout.

## 13. What is UNTESTED on this machine

- The Electron app running **on his Chromebook** (built + launched
  here under Xvfb; the laptop's ChromeOS Linux container is a
  different environment).
- Live biometrics (no authenticator hardware in this VM).
- Hearing TTS audio / live microphone / wake-word trigger (no
  speakers/mic in this VM).
- Live Gemini calls and live integration calls (no API keys in
  this VM — never invent one).

Those stay UNTESTED for his eyes-on test; everything else in this
file was proven here.
