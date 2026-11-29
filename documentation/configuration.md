# Configuration — UNIQUE AI (Master Plan 1, Phase 14)

Every setting comes from the environment (or a `.env` file in the
repo root, loaded by `config/settings.py`). Copy `.env.example` to
`.env` and fill it in. `.env` is gitignored — never commit it, never
paste a key in chat.

No secret is ever hardcoded. If a value is missing, the feature that
needs it reports honestly ("not configured" / "needs-credentials")
instead of pretending to work.

## Backend + database

| Variable | Default | Required? | What it does |
|---|---|---|---|
| `UNIQUE_AI_SECRET_KEY` | *(none)* | **Yes** — for encrypted secrets + encrypted backups | Fernet key (base64 urlsafe 32-byte key) used to encrypt stored API keys/secrets and full-app backups. Generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Without it, encrypt/decrypt raise an error instead of storing plaintext, and backups are honestly plaintext (`"encrypted": false`). **If this key is lost, encrypted backups cannot be decrypted — see `documentation/backup-recovery.md`.** |
| `DATABASE_URL` | `sqlite:///./database/unique_ai.db` | No | SQLAlchemy URL. SQLite first (plan §9) — the default when unset. For the managed PostgreSQL central database (Master Plan 2 v3, Phase 2, user decision 1): `postgresql://user:password@host:5432/unique_ai` (Neon Free Tier; `psycopg2-binary` is pinned in `backend/requirements.txt`). Changing only this variable switches the database — the models use no SQLite-only features. Create/upgrade the tables with `.venv/bin/python -m database.init_db` after changing it (runs the versioned migrations, `database/migrations.py`). No real Neon account is created by the code — the owner creates it. See `documentation/cloud-base.md` §2. |
| `UNIQUE_AI_HOST` | `127.0.0.1` | No | Backend bind address. Keep `127.0.0.1` — the app is a desktop app, never exposed on the LAN. |
| `UNIQUE_AI_PORT` | `8000` | No | Backend port (Option B / `start-desktop.sh`). The Electron app picks a free port itself unless this is set. |
| `UNIQUE_AI_SESSION_HOURS` | `72` | No | Login session lifetime in hours. |
| `UNIQUE_AI_ENV` | `development` | No | `development` or `production`. |

## AI provider (Core Brain, Phase 3)

| Variable | Default | Required? | What it does |
|---|---|---|---|
| `UNIQUE_AI_PROVIDER` | `mock` | No | Primary AI provider: `mock` (test-only, deterministic, replies labelled `[MOCK — test-only, not real AI]`) or `gemini` (real). See `documentation/core-brain.md`. |
| `UNIQUE_AI_FALLBACK_PROVIDERS` | *(empty)* | No | Comma-separated fallback providers, tried in order when the primary keeps failing. Empty by default — the mock is never an implicit fallback (a silent fallback to fake answers would be a lie). |
| `UNIQUE_AI_GEMINI_MODEL` | `gemini-2.5-flash` | No | Gemini model used by the `gemini` provider. |
| `GEMINI_API_KEY` | *(empty)* | Only for real AI | The owner's Gemini API key. Read only from the environment — never hardcoded, never in a committed file. Without it the Gemini provider reports "not configured" and the Gemini TTS fallback reports "fallback unavailable: no API key". Where to get one: Google AI Studio (aistudio.google.com) → Get API key. The key is entered by the owner in the app's Settings or in `.env` — never in chat. |

## Browser workspaces (Phase 8)

| Variable | Default | Required? | What it does |
|---|---|---|---|
| `UNIQUE_AI_WORKSPACE_DIR` | `~/.unique-ai/workspaces` | No | Where each agent's persistent browser profile lives (one directory per agent). Profiles stay outside the repo and are never committed. See `documentation/workspaces.md`. |
| `UNIQUE_AI_CHROMIUM_EXECUTABLE` | *(none — Playwright's bundled Chromium)* | No | **Phase 14, laptop fit:** path to a system Chromium/Chrome binary (e.g. `/usr/bin/google-chrome`). When set, agent workspaces run in it instead of Playwright's bundled Chromium — saving ~858 MB of disk. When unset, Playwright's own Chromium is used exactly as before. The binary must be a Chromium-compatible build; a too-old Chrome may fail to launch a workspace (the error is reported honestly, never faked). |

## Voice system (Phase 11)

| Variable | Default | Required? | What it does |
|---|---|---|---|
| `UNIQUE_AI_WHISPER_MODEL` | `base` | No | faster-whisper STT model (local CPU, no key, ~145 MB download on first use). `tiny` is faster but measurably worse on Urdu; `small` is more accurate but slower. See `documentation/voice.md`. |
| `UNIQUE_AI_PIPER_VOICE_DIR` | `~/.cache/unique-ai/piper-voices` | No | Where local Piper TTS voice models are cached (downloaded once from Hugging Face on first use, ~65 MB per voice). |
| `UNIQUE_AI_GEMINI_TTS_MODEL` | `gemini-2.5-flash-preview-tts` | No | Gemini TTS fallback model (only used when `GEMINI_API_KEY` is set). |

Voice settings that live **in the app, not in env** (per persona,
persisted as `voice.<persona>.*` preference rows, changeable in the
dashboard Voice settings drawer or via `POST /api/voice/settings`):
rate 0.5–2.0, volume 0.0–1.0, pitch 0.5–2.0. Voice choices are fixed
per persona by design — UNIQUE: Edge TTS `ur-PK-AsadNeural`, Gemini
fallback `Salman`, Piper `ur_PK-fasih-medium`; UNICA: Edge TTS
`ur-PK-UzmaNeural`, Gemini fallback `Sulafat`, Piper
`ur_PK-aegis_female-medium` (see `documentation/voice.md` and
`documentation/personas.md`).

## Integrations (Phase 12)

One official API per service; credentials are **environment
variables only** — never hardcoded, never committed, never stored in
the database (so they can never leak through a backup — see
`documentation/backup-recovery.md`). With none set, all eight
honestly report `needs-credentials`. See
`documentation/integrations.md` for where each credential comes
from (developer console / app dashboard of that service).

| Variable | Service | What it is |
|---|---|---|
| `WHATSAPP_ACCESS_TOKEN` | WhatsApp | WhatsApp Business Cloud API token (Graph v19.0) |
| `WHATSAPP_PHONE_NUMBER_ID` | WhatsApp | Phone number ID the token may send from |
| `FACEBOOK_ACCESS_TOKEN` | Facebook | Facebook Graph API v19.0 user/page token |
| `INSTAGRAM_ACCESS_TOKEN` | Instagram | Instagram Graph API v19.0 token |
| `TIKTOK_ACCESS_TOKEN` | TikTok | TikTok API v2 OAuth token |
| `YOUTUBE_API_KEY` | YouTube | YouTube Data API v3 API key (search / read) |
| `YOUTUBE_ACCESS_TOKEN` | YouTube | YouTube Data API v3 OAuth token (writes) |
| `GMAIL_ACCESS_TOKEN` | Gmail | Gmail API v1 OAuth token |
| `GOOGLE_DRIVE_ACCESS_TOKEN` | Google Drive | Drive API v3 OAuth token |
| `GOOGLE_CALENDAR_ACCESS_TOKEN` | Calendar | Calendar API v3 OAuth token |

**Gmail boundary (standing rule):** Gmail is never accessed without
the owner's explicit permission EACH time it is used — the
integration ships `needs-credentials` and no token is ever connected
in this VM.

## Security + Master Lock (Phase 13)

| Variable | Default | Required? | What it does |
|---|---|---|---|
| `UNIQUE_AI_MEMORY_KEY` | — | **Yes** | AES-256 key (base64, 32 bytes) for encrypting long-term memory at rest (audit fix, Defect 1). Generate with `python -c "from security.memory_encryption import generate_memory_key; print(generate_memory_key())"`. Without it the app cannot store or read memories — it fails loudly instead of storing plaintext. |
| `UNIQUE_AI_MEMORY_PREVIOUS_KEY` | — | No | The OLD memory key during rotation: set it when changing `UNIQUE_AI_MEMORY_KEY`, re-encrypt, verify, then remove it. See `documentation/security.md` (Key Management). |
| `UNIQUE_AI_RP_ID` | `localhost` | No | WebAuthn relying-party id: the hostname the authenticator binds the key to. `localhost` is correct for the desktop app. |
| `UNIQUE_AI_ALLOWED_ORIGINS` | `http://localhost:5000,http://127.0.0.1:5000,http://localhost:8000,http://127.0.0.1:8000` | No | Allowed origins for the WebAuthn ceremony — a ceremony from any other origin is refused (anti-phishing). If the app runs on a different port, add that origin here. |

Other security settings live **in the app**: agent permissions
(6 permissions × 7 agents, all granted by default, owner-only
changes via the Security drawer or
`POST /api/security/agents/{agent}/permissions` with confirmation),
the Master Lock (emergency stop / unlock), and biometric enrolment
(WebAuthn platform authenticator as a second factor after password
login). Live biometric verification needs real authenticator
hardware — UNTESTED in this VM. See `documentation/security.md`.

## Map (Phase 10)

No env vars. The map is MapLibre GL JS 5.7.0 **vendored** in
`frontend/vendor/` (no key, no CDN at runtime) with OpenStreetMap
raster tiles (`tile.openstreetmap.org`, free, no key) and Nominatim
geocoding (`nominatim.openstreetmap.org/search`, free, no key,
debounced to its 1-request-per-second policy). Both need internet;
offline, the map panel reports the failure honestly. See
`documentation/map.md`.

## Password policy (plan §12)

- Minimum 8 characters.
- At least one letter and one digit.
- Hashed with **argon2id** (`argon2-cffi`). If argon2-cffi cannot be
  imported, the code falls back to **scrypt** via stdlib `hashlib`
  (see `security/hashing.py`) — the stored hash is self-describing,
  so verification always uses the right algorithm.

## Sessions

- Login returns a 384-bit random bearer token (72 h default expiry,
  see `UNIQUE_AI_SESSION_HOURS`).
- Only the SHA-256 hash of the token is stored in the `sessions` table.
- Logout revokes the session; expired or revoked tokens are rejected.
- Every auth event (register, login success/failure, logout) is written
  to the `audit_logs` table.

## Cloud base (Master Plan 2 v3, Phase 2)

| Variable | Default | Required? | What it does |
|---|---|---|---|
| `CLOUDFLARE_PAGES_URL` | *(empty)* | No | Public URL of the Cloudflare Pages deployment (when the web app/PWA is deployed in Phase 3). Presence marks Cloudflare as `configured` in `GET /api/v1/cloud/status`; empty = `needs-credentials`, local work unaffected. |
| `CLOUDFLARE_R2_BUCKET` | *(empty)* | No | R2 bucket name for backup storage (free tier: 10 GB). Presence marks R2 as `configured`. |
| `UPTIME_ROBOT_MONITOR_URL` | *(empty)* | No | URL of the UptimeRobot monitor for the deployed server (free tier: 50 monitors, 5-minute checks). Presence marks UptimeRobot as `configured`. |

Free-only, always: no variable here activates or pays for anything.
Free servers sleep and there is **no true 24/7 on the free tier**
(see `documentation/cloud-base.md` §4). Per-device sessions
(`GET /api/v1/devices`, `DELETE /api/v1/devices/{id}`) and the
two-step account deletion (`POST /api/v1/account/delete/request` →
`confirm`) are documented in `documentation/cloud-base.md` §5–§6 and
`documentation/security.md`.
