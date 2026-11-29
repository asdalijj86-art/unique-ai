# Desktop dashboard (Master Plan 1, Phase 9, plan §6)

The premium desktop dashboard: dark navy background, electric blue +
violet accents, subtle gold details, smooth transitions, clean typography.
Served by the FastAPI backend so it runs in this VM; Electron packaging
is Phase 14.

## Stack choice + justification

**Plain HTML + CSS + JavaScript** (`frontend/index.html`,
`frontend/styles.css`, `frontend/app.js`) — no framework, no build step,
no npm install, no `dist/` directory.

Plan §13 recommends React + TypeScript "or another justified desktop
framework". The justification for plain static files:

1. **No toolchain, no stale build.** The old app's recurring failure was
   the stale-dist trap: `npm install` does not rebuild the client, and
   `npm start` then serves the old front. With no build step there is no
   stale bundle to serve — what is in `frontend/` is what the browser
   gets.
2. **Runs anywhere the backend runs.** This VM and the user's 10 GB
   Chromebook container both run it with zero extra installs; a React
   toolchain + `node_modules` would cost disk and install time on both.
3. **Nothing is thrown away in Phase 14.** Electron wraps these same
   static files; the dashboard does not need a rewrite to become the
   desktop app.
4. **Fully testable here.** Playwright + headless Chromium (already in
   the venv from Phase 8) load the real served dashboard and exercise
   every wired control — see "Render verification" below.

## Serving

`backend/main.py` serves the dashboard as three explicit file routes —
`GET /` → `index.html`, `GET /app.js`, `GET /styles.css`. This is
deliberately NOT a `StaticFiles` mount: a mount at `/` would answer
unknown `/api/...` paths with the dashboard page (HTTP 200) instead of a
real 404. Test-covered: `GET /api/no-such-endpoint` → 404.

## Layout and wiring

Every visible button performs its real function. Anything belonging to a
later phase is labelled honestly and has no pretend button.

### Top bar

| Control | Real function |
|---|---|
| UNIQUE AI logo | Brand mark (CSS orb, own design) |
| Online/Offline pill | `GET /health`, polled every 15 s; "Offline" when unreachable |
| Notifications | Drawer listing `GET /api/system/activity` (real audit events); badge = event count |
| Voice settings | Drawer with the real voice provider status from `GET /api/voice/status` (Edge/Gemini/Piper, STT model, VAD), working speed/volume/pitch sliders per persona (`POST /api/voice/settings`), and a test-voice button (`POST /api/voice/synthesize`) — Phase 11, see `documentation/voice.md` |
| Settings | Drawer: `GET /api/brain/providers` (active/configured flags, no keys), the Phase 10/11 feature map from `GET /api/system/status`, memory-backup export download |
| Profile | Drawer: `GET /api/auth/me` + sign out (`POST /api/auth/logout`) |
| Sign out | `POST /api/auth/logout`, token cleared, login view shown |

### Left panel — UNIQUE + UNICA, chat, history

- **Animated avatars (own design).** Pure CSS/SVG geometric figures —
  UNIQUE is a blue hexagon figure, UNICA a violet ring figure with a
  gold accent. Both breathe continuously (scale/glow pulse). While an
  answer is being typed out, the speaking persona's avatar gains a gold
  expanding pulse ring and a speaking bob, and its state label reads
  "speaking"; otherwise "idle". No Stonic asset is used anywhere — the
  old silhouette files are deleted in this phase (see below).
- **Persona switching.** Clicking an avatar calls
  `POST /api/personas/switch`; the active persona is highlighted with a
  gold border. Switching is lossless (shared memory, Phase 4).
- **Chat.** `POST /api/brain/chat` with the current `conversation_id`
  (new conversation on first send). Answers render with a typewriter
  effect; the meta line names the answering persona, provider and intent.
  A failed send shows the real error — never a fabricated answer.
- **Conversation history.** `GET /api/memory/conversations`; clicking an
  entry loads it via `GET /api/memory/conversations/{id}`. "New chat"
  starts a fresh conversation.
- **Voice conversation (Phase 11).** A real panel under the chat box:
  “Start talking” opens the microphone (`getUserMedia`, 16 kHz PCM
  over `/ws/voice`); the state line shows idle / listening /
  speaking / reconnecting, the transcript line shows the live
  transcript, and “Stop speaking” interrupts the reply (barge-in).
  While a reply plays, the speaking persona's avatar shows the
  Phase 9 "speaking" pulse. See `documentation/voice.md`.

### Center panel — world map

A real interactive MapLibre world map (Phase 10, plan §7 — see
`documentation/map.md`): vendored MapLibre GL JS 5.7.0, OpenStreetMap
raster tiles with city labels, a Nominatim city-search box with a
results list (debounced, max 1 request/sec), zoom +/- and compass via
MapLibre's navigation control, drag/scroll/keyboard pan and zoom, a
gold marker + popup on the selected city, a selected-city info panel
(name, type, country, state, city, postcode, latitude, longitude —
only fields Nominatim returns), "Reset view" and "Clear marker"
buttons. No static map image is used as a substitute — that would
violate plan §7. Below it, a "Right now" line shows live agent
workload from `GET /api/agents`.

### Right panel — system, resources, agents, security

All data comes from the two new endpoints (see below) plus
`GET /api/agents`:

- **System information:** backend + database status, uptime, load
  averages, CPU count, provider list.
- **Resource monitoring:** memory and disk usage bars (stdlib readings
  only — `os.getloadavg`, `/proc/meminfo`, `shutil.disk_usage`; no
  psutil in this environment).
- **Agent activity:** all seven agents with idle/working dot and open
  task count.
- **Quick controls:** Refresh data (re-fetches everything); Export
  memory (downloads `GET /api/memory/export` as JSON); Close all
  workspaces (`POST /api/workspaces/{agent}/close` for all seven, after
  a confirm dialog).
- **Security status:** active session count, audit event count, whether
  stored secrets are encrypted, conversation/task counts, last security
  event from `GET /api/system/activity`.

### Bottom panel — seven agents

One card per agent from `GET /api/agents`: name, specialty, status dot,
live workload ("N open tasks"). Clicking a card opens that agent's real
workspace in the drawer: `GET /api/workspaces/{agent}` (status, current
URL/title/task, tabs, activity log, latest search results) with working
forms for navigate (`POST .../navigate`), web search
(`POST .../search`), assign task (`POST /api/agents/{name}/task`),
screenshot (`GET .../screenshot`, rendered as an image), and close
(`POST .../close`).

## New API surface (Phase 9)

- `GET /api/system/status` (owner-only) — `{status, database,
  resources: {load_1m/5m/15m, cpu_count, memory_total_mb,
  memory_available_mb, memory_used_percent, disk_total_gb, disk_free_gb,
  disk_used_percent, uptime_seconds}, counts: {users, active_sessions,
  audit_events, conversations, memories, open_agent_tasks,
  distributed_tasks}, providers, secrets_encrypted, workspaces:
  [{agent, status}], features: {interactive_map: {available: true,
  phase: 10, ...}, voice_conversation: {available: true, phase: 11,
  ...}}}`. Readings that are unavailable on a platform are `null`,
  never invented.
- `GET /api/system/activity?limit=N` (owner-only, default 20, capped at
  100) — recent `audit_logs` rows, newest first
  (`{id, event, detail, created_at}`).

Both are covered by `tests/test_dashboard.py` (8 tests): file serving,
panel markers, Phase 10/11 honesty labels, no-Stonic checks, 401/403
paths, payload shape, counts following real activity, activity ordering
and limit.

## What is honestly NOT in this phase

- Emergency stop / agent permissions / audit-log UI beyond the activity
  list — Phase 13.
- Electron packaging — Phase 14.
- Live microphone capture + hearing TTS audio in this VM (no mic/speakers) — the voice loop is proven with pre-recorded audio; see `documentation/voice.md`.

## Removal: the old front is gone

Per the user's binding order and change-report §5, Phase 9 deletes the
entire old `client/` directory (React app + Stonic-style front) including
`client/public/silhouette-mist.webp` and
`client/src/components/SilhouetteAvatar.tsx`. Verified before deletion:
nothing in `backend/`, `frontend/`, `tests/` or `config/` imports or
references `client/` or `server/` paths or the silhouette. `server/`
(the old Node app) is NOT deleted in this phase — Phase 14's cleanup.
Backup copies stay untouched in `~/workspace/unique-ai-backups/`, and
the whole old app remains on branch `stonic-feel-phase1` in git history.

## Render verification

Run the backend, then load the served dashboard in headless Chromium
(Playwright, already in the venv) and exercise it: login, every panel
renders, chat send returns a real answer, persona switch works, an
agent card opens its workspace view, no page errors, no failed local
requests. Evidence is recorded in the Phase 9 commit report (see the
feature-tracking doc); the script used is
`scripts/verify_dashboard.py` (throwaway server on a temp database,
killed afterwards — never the real database).

## Tests

```bash
.venv/bin/python -m pytest tests/ -q            # full suite (222 baseline + 8 new = 230)
.venv/bin/python -m pytest tests/test_dashboard.py -q
```
