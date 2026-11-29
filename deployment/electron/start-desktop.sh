#!/bin/sh
# Start UNIQUE AI as a desktop-like window without Electron
# (Master Plan 1, Phase 14 — the closest equivalent when the Electron
# build cannot run on the machine).
# Starts the FastAPI backend, waits for /health, then opens Chrome in
# --app mode (a window with no browser chrome) on the dashboard.
# Env: UNIQUE_AI_PORT (default 8000), CHROME_BIN (default google-chrome),
# UNIQUE_AI_SECRET_KEY (or a .env file in the repo root).
set -eu
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
PORT="${UNIQUE_AI_PORT:-8000}"
CHROME_BIN="${CHROME_BIN:-google-chrome}"
cd "$REPO"
if [ ! -x "$REPO/.venv/bin/python" ]; then
  echo "No venv at $REPO/.venv — install per documentation/installation.md first." >&2
  exit 1
fi
"$REPO/.venv/bin/python" -m uvicorn backend.main:app --host 127.0.0.1 --port "$PORT" &
BACKEND_PID=$!
trap 'kill $BACKEND_PID 2>/dev/null || true' INT TERM EXIT
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done
curl -fsS "http://127.0.0.1:$PORT/health" || { echo "Backend did not answer /health." >&2; exit 1; }
"$CHROME_BIN" --app="http://127.0.0.1:$PORT/" --no-sandbox
