# Documentation — UNIQUE AI (Master Plan 1)

Start here. The plan itself is the authority:
`files/master-plan-1-unique-ai-development.md` (19 sections, phases
1–14); progress is tracked in
`files/master-plan-1-feature-tracking.md`.

## First steps

- [Installation](installation.md) — install from scratch on Linux,
  Electron desktop app or backend + browser, first-run owner
  registration, clean-install test proof, laptop fit check.
- [Configuration](configuration.md) — every env var (required vs
  optional, where values come from), provider setup, voice settings,
  map notes, security settings.
- [Backup + recovery](backup-recovery.md) — full encrypted backup,
  what it contains and does NOT contain, restore (merge vs replace),
  recovering from a lost secret key, memory export/import.

## Per phase

| Doc | Phase | Covers |
|---|---|---|
| [core-brain.md](core-brain.md) | 3 | Core Brain, provider interface, Gemini + mock providers, tools, code execution |
| [personas.md](personas.md) | 4 | UNIQUE + UNICA, shared memory, lossless switching |
| [memory.md](memory.md) | 5 | Short/long-term memory, search, export/import, brain recall |
| [agents.md](agents.md) | 6 | The seven agents, equal capabilities, shared tools |
| [task-engine.md](task-engine.md) | 7 | Task distribution, dependencies, reassignment |
| [workspaces.md](workspaces.md) | 8 | Per-agent Playwright workspaces, egress relay, Chromium install (incl. the manual route this VM needs) |
| [dashboard.md](dashboard.md) | 9 | Desktop dashboard, avatars, system panel, every-button-works rule |
| [map.md](map.md) | 10 | MapLibre world map, city search (Nominatim), markers |
| [voice.md](voice.md) | 11 | STT/TTS, Edge + Gemini + Piper legs, VAD, barge-in, honest limits (Edge 403 in this VM, no mic/speakers) |
| [integrations.md](integrations.md) | 12 | Eight official-API integrations, draft → confirm, honest statuses |
| [security.md](security.md) | 13 | Agent permissions, audit log, Master Lock, WebAuthn biometrics, backup/restore |

## Verification

- `tests/` — pytest unit + API + integration tests (run
  `.venv/bin/python -m pytest tests/ -q`; expect 333 passed).
- `scripts/verify_final.py` — the final end-to-end verification:
  live server + headless-Chromium dashboard render, one headline
  behaviour per phase, 55/55 checks. Run it twice.
- Per-phase behaviour scripts: `scripts/verify_dashboard.py`,
  `scripts/verify_map.py`, `scripts/verify_voice.py`,
  `scripts/verify_integrations.py`, `scripts/verify_security.py`.

## Packaging

- `deployment/electron/` — the Electron desktop wrapper (`main.js`
  starts the FastAPI backend + opens the dashboard in an app
  window), `package.json` (Electron 35 + electron-builder),
  `build.sh`, `start-desktop.sh` (backend + Chrome `--app` window —
  the desktop-like fallback when Electron is unavailable).
- `deployment/README.md` — packaging notes + measured sizes.
