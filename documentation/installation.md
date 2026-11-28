# Installation — UNIQUE AI (Master Plan 1, Phase 2)

## Requirements

- Python 3.12 (tested with 3.12.3 in this VM)
- git
- (Later phases: Node 20+, Electron, Playwright + Chromium — not needed yet)

## Steps

```bash
git clone <repo-url> unique-ai
cd unique-ai
git checkout master-plan-1

# 1. Environment file — set your secret key (required for encrypted secrets)
cp .env.example .env
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# paste the printed key into .env as UNIQUE_AI_SECRET_KEY=<key>

# 2. Virtual environment + dependencies
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt

# 3. Create the SQLite database (database/unique_ai.db)
.venv/bin/python -m database.init_db

# 4. Run the backend
.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000

# 5. Run the tests
.venv/bin/python -m pytest tests/ -v
```

## Verify it works

```bash
curl http://127.0.0.1:8000/health
# {"status":"ok","database":"ok"}

# Register the owner (first account becomes the owner):
curl -X POST http://127.0.0.1:8000/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{"username":"owner","password":"Password123"}'

# Login:
curl -X POST http://127.0.0.1:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"owner","password":"Password123"}'
# → {"token":"...","token_type":"bearer","user":{...}}

# Authenticated request (replace TOKEN):
curl http://127.0.0.1:8000/api/auth/me -H "Authorization: Bearer TOKEN"
```

## Notes

- The database file (`database/unique_ai.db`) is gitignored — it holds user
  data and must never be committed.
- The old Node app (`client/` + `server/`) is still present as the runnable
  fallback; it is removed phase by phase as replacements land.
- No microphone, camera or speakers are needed for Phase 2. Live
  wake-word, TTS audio, alarm sound and Face Lock camera enrolment cannot
  be tested in a headless VM — those are marked UNTESTED and need the
  user's laptop (see the change report).
