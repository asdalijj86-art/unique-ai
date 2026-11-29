# Seven Live Browser Workspaces (Master Plan 1, Phase 8, plan §5)

Every agent owns ONE independent, persistent, REAL Chromium browser
context — its own profile directory, its own cookies, logins and
history — so workspaces never leak between agents.

## Setup

```bash
.venv/bin/pip install -r backend/requirements.txt   # playwright==1.49.1
.venv/bin/python -m playwright install chromium     # downloads Chromium
```

### Chromium download in this VM — read this

`python -m playwright install chromium` FAILS here: Playwright's own
(Node-based) downloader cannot complete the download ("Download
failure, code=1", twice, after ~3 minutes each time), even though the
same file downloads fine with `curl`. The working route used in this
VM was a manual download + extract:

```bash
cd /tmp
curl -L -o chromium-linux.zip \
  https://cdn.playwright.dev/dbazure/download/playwright/builds/chromium/1148/chromium-linux.zip
curl -L -o chromium-headless-shell-linux.zip \
  https://cdn.playwright.dev/dbazure/download/playwright/builds/chromium/1148/chromium-headless-shell-linux.zip
mkdir -p ~/.cache/ms-playwright/chromium-1148 ~/.cache/ms-playwright/chromium_headless_shell-1148
unzip -q -o chromium-linux.zip -d ~/.cache/ms-playwright/chromium-1148/
unzip -q -o chromium-headless-shell-linux.zip -d ~/.cache/ms-playwright/chromium_headless_shell-1148/
touch ~/.cache/ms-playwright/chromium-1148/INSTALLATION_COMPLETE \
      ~/.cache/ms-playwright/chromium_headless_shell-1148/INSTALLATION_COMPLETE
```

Do NOT run `playwright install chromium` afterwards: it treats
manually-extracted directories as incomplete and DELETES them
(verified). The browser lives in `~/.cache/ms-playwright/`, outside
the repo. The stock Playwright download works on a normal network;
only this VM needed the manual route.

### Profiles

Profiles live OUTSIDE the repo, one directory per agent:

```
~/.unique-ai/workspaces/ORION
~/.unique-ai/workspaces/NOVA
... (PIXEL, ATLAS, NEXUS, QUANTUM, CHRONOS)
```

Override with `UNIQUE_AI_WORKSPACE_DIR`. Never commit profiles, `.db`
files or `.venv`. Tests use throwaway directories.

## What a workspace records

Per agent: status, current task, open tabs + URLs, search activity,
progress status, results + logs, screenshots taken, errors + recovery
status. Read it with `GET /api/workspaces` or
`GET /api/workspaces/{agent}`.

## API (all owner-only)

| Method | Path | Notes |
|---|---|---|
| GET | `/api/workspaces` | All seven with status |
| GET | `/api/workspaces/{agent}` | One workspace |
| POST | `/api/workspaces/{agent}/navigate` `{"url"}` | Real page load |
| POST | `/api/workspaces/{agent}/search` `{"query", "engine"?}` | Real search; results stored on an agent task row |
| GET | `/api/workspaces/{agent}/screenshot` | Real PNG bytes |
| POST | `/api/workspaces/{agent}/close` | Closes the context; profile kept |

Unknown agent → 404, bad input → 400, no token → 401,
non-owner → 403, browser failure → 502.

Search engines: `engine` is optional — `duckduckgo`, `bing` or
`wikipedia`. When omitted the chain DuckDuckGo HTML → Bing →
Wikipedia is tried in order and the first engine that yields real
result titles/URLs wins (results are labelled with their engine).
NOVA leads web search and ORION leads research; either may run a
search under any agent (equal capabilities, plan §3). The search
endpoint runs `AgentService.run_web_search`, so the real titles/URLs
are stored on that agent's `agent_tasks` row. A plain agent task with
capability `web_search` / `research` (created via
`POST /api/agents/{name}/task` with a workspace manager injected)
additionally appends its live workspace results to the row after the
brain's answer.

## Master Plan 2 v3, Phase 6 — versioned surface + new capabilities (v3 §6)

Phase 6 does NOT rebuild the workspaces. The manager above is the
reused Plan 1 machinery, extended with small clearly-marked Phase 6
additions, and the v1 surface below mirrors the old
`/api/workspaces/*` patterns exactly (same owner reads, same
`_mutating_owner` mutations, same `_workspace_browse_allowed`
cross-agent 403, same error mapping). The old routes are untouched.

### New manager capabilities (`browser/manager.py`)

| Method | What it does |
|---|---|
| `read_page(agent)` | Visible text of the current page (capped at 8000 chars) + URL + title; recorded as `last_read` on the workspace. |
| `fill_form(agent, fields, submit_selector=None, confirm=False)` | Sets field values via `evaluate`. A submit button is clicked ONLY when `confirm=True` — a form submit is a sensitive action (v3 §6: owner approval before a sensitive action). `submit_selector` without `confirm` is a validation error, never a silent submit. |
| `download_file(agent, url, filename=None)` | Downloads through the agent's browser into `<base_dir>/<agent>/downloads/`; filename sanitised (no traversal, no absolute paths); returns name/size/bytes. |
| `attach_file(agent, selector, filename)` | `page.set_input_files` from `<base_dir>/<agent>/uploads/<filename>`; the file must already exist there (uploaded first), otherwise an error. |
| `run_workflow(agent, steps)` | Steps `navigate` / `search` / `read` / `fill` / `screenshot` run sequentially; STOPS on the first failure and returns the step index + error (later steps not run); per-step outcomes with `status` (`ok` / `failed`) plus the workspace status each step ended in (`workspace_status`). |
| `share_results(agent, to_agent, note=None)` | Copies the agent's latest search results + last read-page summary into the target agent's `shared_results` (bounded to the last 5, with `from_agent` + timestamp); the source keeps its own. Unknown target → error; sharing with self → error. |
| `register_upload(agent, filename)` | Records an already-saved upload in the agent's state (called by the upload route after it writes the file). |

State + `to_dict` carry the new bounded fields: `shared_results`
(last 5), `downloads` (names), `uploads` (names), `last_read`
(`{url, title, text, at}`).

### Versioned API (`/api/v1/...`, all mirroring the old routes)

| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/workspaces` | All seven with status |
| GET | `/api/v1/agents/{agent}/workspace` | One workspace |
| POST | `/api/v1/agents/{agent}/workspace/navigate` `{"url"}` | Real page load |
| POST | `/api/v1/agents/{agent}/workspace/search` `{"query", "engine"?}` | Real search; results stored on an agent task row (exactly like the old search route) |
| POST | `/api/v1/agents/{agent}/workspace/read` | Read page (see above) |
| POST | `/api/v1/agents/{agent}/workspace/fill` `{"fields": [{selector, value}], "submit_selector"?, "confirm"?}` | Fill; submit needs `confirm=true` or it is a 400 |
| POST | `/api/v1/agents/{agent}/workspace/download` `{"url", "filename"?}` | Download into the agent's `downloads/` |
| POST | `/api/v1/agents/{agent}/workspace/upload` (multipart `file`) | Owner-only; sanitised filename; 10 MB cap; 400 on bad name/oversize. Needs `python-multipart` (in `backend/requirements.txt`). |
| POST | `/api/v1/agents/{agent}/workspace/attach` `{"selector", "filename"}` | Attach an uploaded file to a file input |
| POST | `/api/v1/agents/{agent}/workspace/workflow` `{"steps": [...]}` | Multi-step workflow (see above) |
| POST | `/api/v1/agents/{agent}/workspace/share` `{"to_agent", "note"?}` | Share results with another agent |
| GET | `/api/v1/agents/{agent}/workspace/screenshot` | Real PNG bytes |
| POST | `/api/v1/agents/{agent}/workspace/close` | Closes the context; profile kept |
| POST | `/api/v1/workspaces/close-all` `{"confirm": true}` | Closes all seven; confirm required |

Unknown agent → 404, bad input → 400, no token → 401,
non-owner → 403, browser failure → 502. Mutations are 423 while the
Master Lock is on; reads still work. An agent context may only drive
its OWN workspace (cross-agent use → 403).

### Controller wiring (the gap Phase 6 closes)

`TaskEngine` and `AgentController` now take an optional
`workspace_manager`, threaded into the engine's own `AgentService`,
and the v1 controller routes pass `app.state.workspace_manager`.
After a successful brain run, a subtask whose capability is
`web_search` / `research` appends the real live workspace search
results via the REUSED `AgentService._append_live_web_results` (no
duplicated logic) — so a Controller task's combined answer carries
real result titles/URLs. A workspace failure is recorded honestly
and never fakes the subtask's `done` state. Without a manager, the
engine/Controller behave exactly as in Phase 5 (brain only).

### Dashboard

The agent workspace drawer now calls only the v1 surface, with Read
page + Download + Upload + Workflow + Share controls added, and
shows the last read page, shared results, downloads and uploads.
The Agents drawer note that said workspaces "arrive in Phase 6" now
says they are live. The service-worker cache name stays
`unique-ai-shell-v1` (pinned by `tests/test_phase3_web_pwa.py`,
which asserts the literal string) — so a Phase 6 `app.js` change
does not invalidate old cached app shells; bumping it needs that
test's literal updated in a later phase (same nuance as Phases 4/5).

### Honest limits (Phase 6)

- **Uploads are owner-provided files only** — the agent can only
  attach a file the owner already uploaded into its `uploads/`
  directory; it cannot reach the owner's filesystem.
- **Form submit needs explicit confirmation** (`confirm=true`) on
  every submit — there is no standing approval, and the manager
  refuses a submit without it.
- **Workflow failure stops the workflow** — a failed step's later
  steps never run; the response names the step index + error.
- **Read text is visible text** (`innerText`, capped at 8000 chars)
  — what the page really shows. On this VM's network the served
  example.com page carries no `<h1>` in the DOM, so its visible text
  starts with the paragraph, not "Example Domain" (the title still
  reads "Example Domain"); the read reports what is really there.
- **No live Gemini key** in this VM: Controller tasks run on the
  mock provider; the browser work itself is real (real Chromium,
  real page loads, real searches).
- **No background worker yet** — a workflow / Controller task only
  runs while its API call is executing.

## Honest limits

- **Logins / CAPTCHA / MFA / rate limits are never bypassed.** A
  sign-in page reports `login_required`, a CAPTCHA / bot-check page
  reports `challenge_detected`, with the URL. The workspace stops
  there; the owner signs in.
- **No fake activity.** A workspace that never opened is `closed`;
  a failed navigation is `error` with the message in `last_error`;
  a search that only meets block pages returns
  `challenge_detected` with zero results — never invented titles.
- **Headless only in this VM** (no display). The desktop dashboard
  (Phase 9) will surface the workspaces visually.
- **No live Gemini key** in this VM: agent tasks run on the mock
  provider; the browser work itself is real (real Chromium, real
  page loads, real searches).
- **Certificate validation** is off ONLY while the egress relay is
  in use (see below); on a normal network it stays on.

## This VM's network (egress proxy + MITM)

This VM reaches the internet only through an authenticated egress
proxy (`HTTPS_PROXY` in the environment) that also re-signs TLS with
its own CA. Two consequences, both verified with Chromium's own net
log:

1. Chromium never sends `Proxy-Authorization` preemptively — it waits
   for a `407`, but this proxy answers a missing credential with
   `403 "The proxy did not authorize this connection."`
   (`policy_denied`), so every tunnel fails with
   `ERR_TUNNEL_CONNECTION_FAILED`. The manager therefore starts a
   loopback-only relay (`browser/egress_relay.py`) when the
   environment configures an authenticated proxy: Chromium talks to
   the relay on `127.0.0.1`, the relay re-issues the request to the
   egress proxy WITH the credential and splices the bytes through.
   The credential comes only from the environment, is never logged
   or written anywhere, and the relay never starts when no
   authenticated proxy is configured (direct internet, e.g. the
   user's laptop).
2. The proxy MITMs TLS (its chain is issued by a sandbox egress CA),
   so strict certificate validation fails in Chromium
   (`ERR_CERT_AUTHORITY_INVALID`; the `SSL_CERT_FILE` bundle is not
   honoured by Chromium's verifier). The manager therefore sets
   `ignore_https_errors=True` ONLY while the relay is in use.

The relay also connects to loopback targets DIRECTLY (never via the
egress proxy — from the proxy's network that address would mean the
proxy itself). This matters because Chromium routes loopback requests
to its configured proxy in this build: Playwright always adds
`--proxy-bypass-list=<-loopback>`, and an explicitly-set bypass list
does not bypass loopback here (verified: with an explicit list the
loopback request failed; without it the same request loaded — yet
Playwright adds the flag anyway). So no bypass list is set in the
manager, and the relay is the place that gets loopback right.

## Search engines from this VM — honest status

This VM's egress IP is bot-blocked by the general search engines:

- **DuckDuckGo HTML**: serves its "anomaly" bot-block page (HTTP 202,
  visible text "If this persists, please email us…"). Detected as
  `challenge_detected`. Its JS site answers 418 the same way.
- **Bing**: loads but yields no result links here (and times out at
  `domcontentloaded`); treated as no results.
- **Brave**: serves an explicit Captcha page (`challenge_detected`).
- **Ecosia / Mojeek**: their own firewalls answer 403 to this egress.
- **Yahoo / SearXNG**: browser-check / hang.
- **Wikipedia search**: WORKS — real results with real titles/URLs
  (e.g. "photosynthetic quantum coherence" → 17 results, "Quantum
  biology" first). The query URL carries `fulltext=1` so a query with
  an exact article match returns the results list instead of
  302-redirecting to the article (that redirect aborts through this
  VM's MITM proxy with `ERR_ABORTED`).

That is why the chain ends at Wikipedia: it is the engine that
demonstrably answers from restricted networks. On a normal network
DuckDuckGo/Bing answer first and Wikipedia is never reached. The
default-chain test asserts the honest outcome either way (real
results, or `challenge_detected` with none fabricated).

## Tests

- `tests/test_workspaces.py` — manager unit tests (tmp profiles):
  roster + separate profiles, real example.com load, unreachable-host
  error, real Wikipedia search, default-chain honesty, real PNG
  screenshot, workspace independence, close + reopen, login/CAPTCHA
  gate detection on a loopback server, `AgentService.run_web_search`
  (results on the task row, challenge → failed row, no manager →
  clear error, non-web tasks never touch the browser).
- `tests/test_workspaces_api.py` — API tests incl. auth/404/400 and
  live navigate/search/screenshot/close round-trips.
- `tests/test_phase6_agent_browsers.py` — Phase 6 (v3 §6): the v1
  surface (list/get, seven distinct workspaces, separate sessions),
  the auth matrix (401/403/404/400/423 + agent-context cross-agent
  403), live navigate/read/Wikipedia search/screenshot/close,
  fill/download/upload/attach against a local loopback server,
  workflows (success + honest stop on failure), share NOVA→ORION,
  Controller web steps carrying real wikipedia.org URLs, v1
  close-all. Full suite: **pytest 462 old + 23 new, run by the
  Phase 6 builder (see the phase report for the counts/log)**.

Full suite: **pytest 222/222, run twice**.
