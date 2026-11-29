# UNIQUE AI

A complete, functional, professional desktop AI assistant — built per
**Master Plan 1** («UNIQUE AI — MASTER DEVELOPMENT & COMPLETE CODING FILE»,
`files/master-plan-1-unique-ai-development.md`, 19 sections, phases 1–14).

Two AI personalities — **UNIQUE** (male) and **UNICA** (female) — with
shared memory, coordinating seven agents: **ORION** (Research), **NOVA**
(Web Search), **PIXEL** (Social Media), **ATLAS** (Files/Documents),
**NEXUS** (Coding), **QUANTUM** (Data Analysis), **CHRONOS** (Scheduling).
Names are specialties, not restrictions: every agent can do every task.

## Project structure (plan §14)

```
UNIQUE-AI/
├── frontend/        # Desktop dashboard (Phase 9: plain HTML/CSS/JS, no build step — Electron wraps the same files in Phase 14)
├── backend/         # Python + FastAPI backend (this phase)
│   ├── main.py          # app factory, /health, /api/auth/*
│   └── requirements.txt # pinned dependencies
├── core_brain/      # Central reasoning + orchestration (Phase 3)
├── personalities/   # UNIQUE + UNICA (Phase 4)
├── voice/           # STT/TTS, Urdu, streaming, VAD (Phase 11)
├── memory/          # Shared memory services (Phase 5)
├── agents/          # ORION…CHRONOS (Phase 6)
├── browser/         # Per-agent live workspaces, Playwright (Phase 8)
├── task_engine/     # Task distribution + collaboration (Phase 7)
├── integrations/    # WhatsApp/Facebook/Instagram/TikTok/YouTube/Gmail/Drive/Calendar (Phase 12)
├── world_map/       # MapLibre interactive world map (Phase 10)
├── security/        # Auth, argon2id hashing, Fernet secrets, audit log, agent permissions, Master Lock, WebAuthn biometrics, full-app backup (Phases 2 + 13)
├── database/        # SQLite layer via SQLAlchemy (this phase; PostgreSQL later)
├── tests/           # pytest unit + API tests (this phase)
├── deployment/      # Electron packaging (Phase 14)
├── documentation/   # Installation + configuration guides
├── config/          # Environment-based settings
├── README.md
└── .env.example
```

## Status — all 14 phases complete

- [x] Phase 1 — Inspect + feasibility report (see `files/master-plan-1-feasibility-report.md`)
- [x] **Phase 2 — Project structure, SQLite database, owner authentication**
- [x] **Phase 3 — UNIQUE CORE BRAIN + AI provider interface** (see `documentation/core-brain.md`)
- [x] **Phase 4 — UNIQUE + UNICA personalities** (see `documentation/personas.md`)
- [x] Phase 5 — Shared memory (see `documentation/memory.md`)
- [x] Phase 6 — Seven agents (see `documentation/agents.md`)
- [x] Phase 7 — Task distribution engine (see `documentation/task-engine.md`)
- [x] Phase 8 — Seven live browser workspaces (see `documentation/workspaces.md`)
- [x] Phase 9 — Desktop dashboard + avatars (see `documentation/dashboard.md`)
- [x] Phase 10 — Interactive world map (MapLibre) (see `documentation/map.md`)
- [x] Phase 11 — Voice system (see `documentation/voice.md`)
- [x] Phase 12 — Integrations (see `documentation/integrations.md`)
- [x] Phase 13 — Security, emergency stop, logs, backups (see `documentation/security.md`)
- [x] Phase 14 — Automated tests, bug fixes, installation (see `documentation/installation.md`, `documentation/configuration.md`, `documentation/backup-recovery.md`)

## Phase 2 — what was built

- **SQLite database** (`database/`): SQLAlchemy 2.0 models for users,
  sessions, memories (short/long-term, per persona), conversations +
  messages, preferences, projects, agent tasks, audit logs — all with
  created/updated timestamps. `python -m database.init_db` creates the DB.
  The same models work against PostgreSQL later by changing `DATABASE_URL`.
- **Authentication** (`security/` + `backend/main.py`): owner registration
  (first account = owner), login, logout, bearer session tokens with
  expiry (only the token hash is stored), argon2id password hashing
  (scrypt fallback documented in `security/hashing.py`), password policy
  (minimum 8 characters, at least one letter and one digit), audit-log
  entries for every auth event, and Fernet-encrypted secrets storage
  (key from `UNIQUE_AI_SECRET_KEY` only — never hardcoded).
- **Tests** (`tests/`): pytest — database CRUD + constraints, auth service
  + HTTP API (register, login, wrong password, expiry, logout, audit log).

- [x] **Phase 5 — Shared memory** (see `documentation/memory.md`)

## Phase 5 — what was built

- **Memory service** (`memory/service.py`): long-term memory (notes /
  learnings / preferences / facts, per-persona and shared), short-term
  memory (recent conversation turns, read back from the messages the
  brain already persists), conversation history, preferences, project
  memory (notes linked by `Memory.project_id`), agent task history,
  LIKE-based ranked search over memories + messages (stopwords dropped,
  plural/substring matching; FTS5 deliberately not used — it is
  SQLite-only and the plan requires PostgreSQL portability), audited
  edit/delete, JSON export + Fernet-encrypted backup (plaintext with
  `"encrypted": false` when no key is configured — never claimed
  otherwise) + deterministic merge-or-replace import with per-section
  counts.
- **Brain recall**: `POST /api/brain/chat` recalls up to 5 relevant
  long-term memories + the last 6 conversation turns, passes both into
  the provider call, and reports `recalled_memories` + `recent_turns`
  in the response. The mock provider echoes recalled context in its
  answer, proving the recall reached the model. Live Gemini recall is
  UNTESTED (no API key in this VM).
- **API** (`backend/main.py`): all `/api/memory/*` endpoints, owner-only
  (non-owner → 403); unknown IDs → 404, bad input → 400.
- **Old memory untouched**: the old app's vault/JSON stores are never
  read, migrated or deleted — the new SQLite memory starts empty.
- **Tests** (`tests/`): 40 new memory + brain-recall tests. Full suite: 126 passed.

## Phase 4 — what was built

- **Personas** (`personalities/`): UNIQUE (male) and UNICA (female,
  default) — identity, system prompt, Urdu/English/Roman Urdu, shared
  memory + conversation context, and a delegation interface to all seven
  agents (`persona.delegate(agent, title)`). Voice configs are defined
  per persona (Edge TTS neural voices + Gemini TTS fallback) and are
  **wired** by Phase 11 (see `documentation/voice.md`).
- **Lossless switching**: the active persona is one `preferences` row
  (`active_persona`); switching never touches conversations, messages or
  agent tasks. Owner-only (`POST /api/personas/switch`), audited.
- **Brain wiring**: `POST /api/brain/chat` without `persona` uses the
  active persona; an explicit value overrides it for that turn only;
  unknown persona → 400; the conversation row records the persona that
  answered.
- **Tests** (`tests/`): 18 new persona unit + API tests, including the
  lossless-switch proof. Full suite: 86 passed.

## Phase 12 — what was built

- **Integrations** (`integrations/` + `backend/main.py`): eight real
  official-API clients — WhatsApp Business Cloud API, Facebook /
  Instagram Graph API v19.0, TikTok API v2, YouTube Data API v3,
  Gmail API v1, Drive API v3, Calendar API v3 — with honest statuses
  (`needs-credentials` with no credentials configured, `connected`
  only after a live probe succeeds), credential gating from
  environment variables only, read/search workflows, and a two-step
  draft → confirm flow for every send / publish / delete (no direct
  send endpoint exists). TikTok / YouTube video publishing is
  honestly unavailable (upload flows not built) and refused, not
  faked. Gmail ships `needs-credentials` under the standing boundary:
  never accessed without the owner's explicit permission each time.
  Dashboard: top-bar **Integrations** drawer with status badges,
  Test buttons and draft/confirm controls. See
  `documentation/integrations.md`.
- **Tests** (`tests/`): 27 new integration tests. Full suite: 300 passed.

## Phase 13 — what was built

- **Agent permissions** (`security/permissions.py`): six permissions
  (browse, send/publish, files, integrations, voice, tasks) per agent,
  all granted by default, owner-only changes via
  `GET/POST /api/security/agents/{agent}/permissions` (confirmation
  required). Enforced at the point of action: task engine (per-subtask,
  retried once with a permitted agent, then an honest failure), agent
  task creation, workspace navigate/search (the workspace's agent),
  integration draft/confirm (agent context). Refusals are 403 + a
  `security.permission_denied` audit row.
- **Audit logs** (`security/audit.py` + `GET /api/security/audit`):
  every sensitive action now writes a row — logins, persona switches,
  settings/voice changes, integration draft/confirm/test/read,
  workspace navigate/search/close, backups, permission changes,
  emergency stop/unlock, deletions. Paginated, filterable by
  event/user. The dashboard Security panel shows the recent trail.
- **Secure backup + restore** (`security/backup.py`):
  `GET /api/security/backup` (full app: memory, permissions, voice
  settings, integration metadata — never credential values;
  Fernet-encrypted when a key is set, honestly plaintext otherwise)
  and `POST /api/security/restore` (needs `confirm: true` + the
  backup's own id; merge/replace stated explicitly).
- **Master Lock** (`security/lock.py`): one owner-only action
  (`POST /api/security/emergency-stop`) closes all seven workspaces,
  halts the task engine and locks the app — mutating APIs refuse with
  423 until `POST /api/security/unlock`. The lock survives a restart
  (stored in preferences). The dashboard shows a red banner while
  locked.
- **Confirmation before destructive actions**: memory/conversation
  delete, workspace close-all (`POST /api/workspaces/close-all`),
  permission changes, backup restore, emergency stop/unlock and
  biometric removal all require an explicit confirmation and are
  audited; calls without it are refused.
- **Agents can never touch security**: any request carrying an
  `X-Agent-Name` header is refused (403 + `security.agent_refused`)
  on every `/api/security/*` endpoint, persona switch, settings and
  chat — proven by a test that attempts exactly that.
- **Biometrics** (`security/webauthn.py`): optional WebAuthn platform
  authenticator as a second factor after password login — real
  ceremony verification (challenge, origin, RP ID hash, ES256
  signature, signature counter) with a minimal CBOR codec and no new
  dependency. Live verification on a real device is UNTESTED in this
  VM (no authenticator hardware); the dashboard honestly reports
  "not supported on this device" there, and the ceremony code is
  unit-tested with real P-256 keys. See `documentation/security.md`.
- **Tests**: 29 new security tests; behaviour verification
  `scripts/verify_security.py` 51/51.

## Phase 14 — what was built

- **Full user-journey test** (`tests/test_phase14_journey.py`):
  register → chat → memory → voice settings → persona switch →
  agent task → distributed task → workspaces → map files →
  integration draft (nothing sent) → full backup → delete →
  restore → Master Lock → unlock → chat works again, plus the audit
  trail. And a regression test that the old Node app stays gone.
- **Final verification** (`scripts/verify_final.py`): live server on
  a throwaway DB + headless-Chromium dashboard render, one headline
  behaviour per phase — **55/55 checks, run twice** (screenshots
  `/tmp/phase14-verify/dashboard-map.png` + `dashboard-locked.png`).
  Three of its checks caught real script bugs during the run (wrong
  response-field names); the product was correct each time.
- **Electron desktop app** (`deployment/electron/`): real main
  process that starts the FastAPI backend + opens the dashboard in
  an app window; packaged with electron-builder
  (`dist/linux-unpacked/`, 277 MB) and proven to launch under Xvfb
  (backend up, `/health` ok, window loaded the dashboard). The
  packaged app does not bundle Python — it finds the checkout venv.
  A `start-desktop.sh` fallback (backend + Chrome `--app` window)
  ships for machines where Electron cannot run.
- **Laptop fit check** (honest): the full install is ~2.3 GB and
  does **not** fit in the 838 MB free on his 10 GB Chromebook
  container without freeing space first. New escape hatch:
  `UNIQUE_AI_CHROMIUM_EXECUTABLE` lets workspaces share the system
  Chrome instead of Playwright's 858 MB Chromium. See
  `documentation/installation.md` §10.
- **Cleanup:** the old Node backend (`server/`, 25 tracked files +
  86 MB `node_modules` + 14 MB `dist`), the 25 old `.mjs` test
  scripts, `security-selftest.mjs` and the root `package.json` were
  removed — nothing in the new code imported them. The old
  server's user-data snapshot was preserved at
  `~/workspace/unique-ai-old-server-data/`; its code survives on
  branch `stonic-feel-phase1` and in the untouched safety backup.
  The Chrome extension was kept (it makes no API calls) with its
  local URL moved from `:5000` to `:8000`.
- **Docs:** `documentation/installation.md` (rewritten, proven by a
  clean-checkout install test), `documentation/configuration.md`
  (every env var), `documentation/backup-recovery.md` (new),
  `documentation/README.md` (index). The root README phase
  checklist now reflects the true final state (Phases 6–9 were
  unchecked — fixed).
- **Tests**: 4 new tests; full suite **333 passed** (run twice on the final tree).

## Quick start (development)

See `documentation/installation.md` and `documentation/configuration.md`.

```bash
cp .env.example .env   # then set UNIQUE_AI_SECRET_KEY (see .env.example)
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
.venv/bin/python -m database.init_db
.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000
# Tests:
.venv/bin/python -m pytest tests/ -v
```

## Notes

- **Old app removal (complete in Phase 14):** the previous web app
  is removed phase by phase as each replacement was built and
  verified (see `files/master-plan-1-change-report.md` §5). Phase 9
  deleted the old React front (`client/`, including the silhouette
  face) and replaced it with the new dashboard in `frontend/`; Phase
  14 deleted the old Node server (`server/`), the old `.mjs` test
  scripts, `security-selftest.mjs` and the root `package.json`. The
  old app stays safe on branch `stonic-feel-phase1`, in git history,
  and in the untouched safety backups. The old README's API notes
  (`/api/openai/chat`, `/api/openai/speech`, `/api/healthz`)
  described that old Node server, not the new Python backend.
- **Branch:** work happens on branch `master-plan-1` only. `main` and
  `stonic-feel-phase1` are never touched; nothing is pushed without the
  user's say-so.
- **Secrets:** never put an API key or password in chat or in a committed
  file. The Gemini key is entered by the owner in the app's Settings.
- **24/7 operation** requires a powered computer/server, internet and
  available service providers (plan §2).
