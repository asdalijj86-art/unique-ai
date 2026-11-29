# frontend/ — Desktop dashboard (Master Plan 1, Phase 9)

The premium desktop dashboard (plan §6): top bar, left chat panel, CENTER
world-map panel, right system panel, bottom agent bar — plus animated
UNIQUE + UNICA avatars.

## Stack

Plain HTML + CSS + JavaScript — no framework, no build step, no npm, no
`dist/` directory. The FastAPI backend serves the three files directly
(`GET /`, `/app.js`, `/styles.css` as explicit file routes in
`backend/main.py`, deliberately NOT a `StaticFiles` mount, so unknown
`/api` paths still return a real 404).

Why not React + TypeScript (the plan §13 recommendation)? A zero-build
dashboard runs identically in this VM and on the user's 10 GB Chromebook
container with no toolchain to install and no client bundle that can go
stale (the stale-dist trap: installing a package does not rebuild the
client). Electron packaging in Phase 14 wraps these same static files,
so nothing built here is thrown away. See `documentation/dashboard.md`
for the full justification.

## Files

- `index.html` — layout: top bar, left / center / right panels, bottom
  agent bar, login view, slide-over drawer.
- `styles.css` — dark navy theme, electric blue + violet accents, subtle
  gold details; avatar breathing/speaking animations.
- `app.js` — all wiring. Every control calls a real backend endpoint
  (`/api/brain/chat`, `/api/personas`, `/api/memory/conversations`,
  `/api/agents`, `/api/workspaces/*`, `/api/system/*`).

## Honest limits (by design, not by accident)

- The CENTER panel is a labelled placeholder until Phase 10 adds the real
  MapLibre interactive map. It is never a fake or static-image map.
- There is no voice-conversation button: streaming voice is Phase 11.
  The voice-settings panel shows the real configured voice per persona
  (from `GET /api/personas`) and says so plainly.

## Run it

```bash
.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Then open http://127.0.0.1:8000 — sign in with the owner account (or
create it from the login screen on first run).
