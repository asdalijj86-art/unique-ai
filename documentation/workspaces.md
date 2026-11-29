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

Full suite: **pytest 222/222, run twice**.
