#!/bin/sh
# Build the UNIQUE AI Electron desktop app (Master Plan 1, Phase 14).
# Run from deployment/electron/. Produces dist/linux-unpacked/
# (run it with ./dist/linux-unpacked/unique-ai --no-sandbox) and,
# with `npm run dist`, an AppImage.
# Needs: Node 20+ and npm. The backend itself (Python venv +
# dependencies) must already be installed per
# documentation/installation.md §3-4 — the packaged app does NOT
# bundle Python; it starts the backend with the venv it finds
# (UNIQUE_AI_PYTHON, else a .venv found by walking up, else python3).
set -eu
cd "$(dirname "$0")"
npm install --no-audit --no-fund
npm run pack
echo "Built: $(pwd)/dist/linux-unpacked/ (run ./dist/linux-unpacked/unique-ai --no-sandbox)"
du -sh dist
