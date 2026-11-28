# Configuration — UNIQUE AI (Master Plan 1, Phase 2)

All settings come from the environment (or a `.env` file in the repo root,
loaded by `config/settings.py`). Copy `.env.example` to `.env` and fill it
in. `.env` is gitignored — never commit it.

| Variable | Default | Meaning |
|---|---|---|
| `UNIQUE_AI_SECRET_KEY` | *(none — required for secrets)* | Fernet key (base64 urlsafe 32-byte key) used to encrypt stored API keys/secrets. Generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Without it, encrypt/decrypt raise an error instead of storing plaintext. |
| `DATABASE_URL` | `sqlite:///./database/unique_ai.db` | SQLAlchemy URL. SQLite first (plan §9). For PostgreSQL later: `postgresql+psycopg2://user:password@host:5432/unique_ai` (add `psycopg2` to requirements then). |
| `UNIQUE_AI_HOST` | `127.0.0.1` | Backend bind address. |
| `UNIQUE_AI_PORT` | `8000` | Backend port. |
| `UNIQUE_AI_SESSION_HOURS` | `72` | Login session lifetime in hours. |
| `UNIQUE_AI_ENV` | `development` | `development` or `production`. |
| `GEMINI_API_KEY` | *(empty)* | Reserved for Phase 3 (AI provider interface). The owner's key is entered in the app's Settings, never in chat or a committed file. |

## Password policy (plan §12)

- Minimum 8 characters.
- At least one letter and one digit.
- Hashed with **argon2id** (`argon2-cffi`). If argon2-cffi cannot be
  imported, the code falls back to **scrypt** via stdlib `hashlib`
  (see `security/hashing.py`) — the stored hash is self-describing, so
  verification always uses the right algorithm.

## Sessions

- Login returns a 384-bit random bearer token (72 h default expiry).
- Only the SHA-256 hash of the token is stored in the `sessions` table.
- Logout revokes the session; expired or revoked tokens are rejected.
- Every auth event (register, login success/failure, logout) is written
  to the `audit_logs` table.

## Switching databases

Change only `DATABASE_URL` — the SQLAlchemy models in `database/models.py`
use no SQLite-only features. Create the tables with
`.venv/bin/python -m database.init_db` after changing the URL.
