# Integrations — social media + other services (Master Plan 1, Phase 12, plan §11)

Eight modular integrations, each a real client for its service's
**official API** over plain HTTPS REST (`httpx`, already a pinned
dependency). No unofficial scraping, no invented endpoints, and **no
browser automation is needed for any of these** — every workflow
below is served by a documented REST endpoint, so the plan's
"approved browser automation only where appropriate" resolves to:
not appropriate anywhere here.

## Honest statuses

A status can only become `connected` after a live
`test_connection()` call succeeded with real credentials:

| Status | Meaning |
|---|---|
| `needs-credentials` | Required credentials are not configured. This is the shipped state for all eight in this VM — correct, not a failure. |
| `not-connected` | Credentials are configured but no live test has succeeded yet. |
| `connected` | The last live test succeeded (account facts shown, never a token). |
| `error` | The last live test failed, with the real provider error. |

The API never reports `connected` without a successful live call,
and no credential value ever appears in any response (test-covered).

## Credentials — environment variables only

Credentials are read from the environment **at call time**. They are
never hardcoded, never written to a file, never logged, and never
returned by the API. Phase 13 adds an encrypted secrets store; until
then the environment is the only source. Set them in the server's
environment (or `.env`, which is gitignored — see `.env.example`).

> **Phase 9 update (Master Plan 2 v3, §16/§17):** the sentence above
> is now history. The per-person encrypted API-key store is WIRED
> (`security/api_keys.py`, one encrypted row per owner + provider,
> AES-256-GCM via `security/memory_encryption.py`). The store is the
> FIRST source; environment variables are only the documented legacy
> fallback for providers with no stored key. The table below still
> lists the env vars, because they are the fallback names — and two
> of them are deliberately NOT mapped to the store (see below).

| Integration | Env var(s) | Where it comes from |
|---|---|---|
| WhatsApp | `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID` | Meta for Developers → your WhatsApp app → API Setup |
| Facebook | `FACEBOOK_ACCESS_TOKEN` | Meta for Developers → Graph API Explorer, or a long-lived Page token |
| Instagram | `INSTAGRAM_ACCESS_TOKEN` | Meta for Developers → Instagram Graph API (Business/Creator account) |
| TikTok | `TIKTOK_ACCESS_TOKEN` | TikTok for Developers → Login Kit OAuth for the owner's account |
| YouTube | `YOUTUBE_API_KEY` (read/search) and/or `YOUTUBE_ACCESS_TOKEN` (OAuth, channel workflows) | Google Cloud Console → YouTube Data API v3 key / OAuth client |
| Gmail | `GMAIL_ACCESS_TOKEN` | Google Cloud Console → OAuth 2.0, granted by the owner **per action, each time** (standing boundary — see below) |
| Google Drive | `GOOGLE_DRIVE_ACCESS_TOKEN` | Google Cloud Console → OAuth 2.0 (Drive scope) |
| Calendar | `GOOGLE_CALENDAR_ACCESS_TOKEN` | Google Cloud Console → OAuth 2.0 (Calendar scope) |

HTTP goes through the same egress helpers as the voice pipeline
(`voice.proxy`): the proxy is passed explicitly with
`trust_env=False` and TLS uses the system CA bundle, so the calls
work behind this VM's authenticated MITM egress proxy and on a
normal network alike.

## The confirmation rule (enforced in code)

Every send / publish / delete / irreversible action is two-step:

1. `POST /api/integrations/{name}/draft` — validates the action and
   payload, stores a draft, executes **nothing**. Returns the draft id
   and `requires_confirmation: true`.
2. `POST /api/integrations/{name}/confirm` with that draft id — only
   now does the provider call happen.

A draft cannot be confirmed twice (second confirm → 409). A confirm
without credentials → 409 and the draft **stays pending**, so the
owner can add credentials and confirm the same draft later. A
provider failure at confirm time marks the draft `failed` with the
real error. Both steps are written to the audit log
(`integration.draft_created`, `integration.confirmed`).

**There is no direct send/publish endpoint anywhere in the app** —
a mutating action without a confirmed draft has nowhere to go
(test-covered: `/send`, `/publish`, `/execute` all 404). Read-only
workflows (search / list / profile) execute immediately via
`POST /api/integrations/{name}/read` — nothing is sent, so no
confirmation is needed — but they are still credential-gated (409
without credentials).

Drafts live in memory on the app instance and are dropped on
restart — the safe direction: nothing can be confirmed that the
owner did not create in this run. Phase 13 owns durable security
state.

## Per-service workflows

### WhatsApp — WhatsApp Business Cloud API (Meta Graph API v19.0)
- `phone_number_info` (read): display number + verification state.
- `send_message` (mutating, draft → confirm): text message to an
  E.164 number (`to`, `body`).
- Honest limit: incoming messages are delivered by the Cloud API to
  the owner's webhook — there is no pull/read-messages REST endpoint,
  so none is offered.

### Facebook — Meta Graph API v19.0
- `profile_info`, `list_posts` (read).
- `publish_post` (mutating, draft → confirm): text post to `/me/feed`
  (user token = profile, Page token = Page; publishing needs
  `pages_manage_posts`).

### Instagram — Instagram Graph API v19.0
- `profile_info`, `list_media` (read).
- `publish_photo` (mutating, draft → confirm): the API's real
  two-step flow — create a media container from a public `image_url`
  + `caption`, then publish it — both steps inside the single confirm
  call. Needs a Business/Creator account.

### TikTok — TikTok API v2
- `profile_info`, `list_videos` (read).
- `publish_video` — **not available in this phase**: publishing needs
  the Content Posting API upload flow (init → upload the video bytes
  → publish) with a video file supplied by the owner. It is listed as
  unavailable with that reason, and drafts for it are refused (400)
  instead of pretending to publish.

### YouTube — YouTube Data API v3
- `search` (read): public search; works with the API key **or** the
  OAuth token. The API-key probe fetches one well-known public video,
  which proves the key without touching any account.
- `channel_info` (read, OAuth): the owner's channel.
- `create_playlist`, `update_video_title` (mutating, draft → confirm):
  real single REST calls. `update_video_title` first fetches the
  current snippet so nothing else about the video is lost.
- `publish_video` — **not available in this phase**: uploading needs
  the resumable-upload flow with the video bytes. Refused (400) with
  that reason, same as TikTok.

### Gmail — Gmail API v1
- `profile_info`, `search_messages`, `read_message` (read).
- `send_message`, `create_draft` (mutating, draft → confirm).
- **Standing user boundary (absolute):** Gmail is never read, sent,
  drafted or retrieved without the owner's explicit permission EACH
  time. This build never connects to his real account, never attempts
  OAuth against it, and never uses any Gmail connector or token found
  in this environment. The module ships as `needs-credentials` /
  `needs owner authorization` until he grants access himself.

### Google Drive — Drive API v3
- `about`, `search_files`, `list_files` (read).
- `create_folder`, `rename_file` (mutating, draft → confirm).

### Calendar — Google Calendar API v3
- `list_calendars`, `list_events` (read, upcoming on the primary calendar).
- `create_event`, `delete_event` (mutating, draft → confirm).
  Deleting is irreversible, which is exactly why it goes through the
  two-step flow.

## API

All endpoints are owner-only (no token → 401, non-owner → 403).
Unknown integration → 404. Bad action/payload → 400. No credentials
→ 409. Provider failure → 502.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/integrations` | All eight, with honest statuses |
| GET | `/api/integrations/{name}` | Detail: credentials, workflows, last test |
| POST | `/api/integrations/{name}/test` | One live connection test |
| POST | `/api/integrations/{name}/read` | A read-only workflow (`{action, params}`) |
| POST | `/api/integrations/{name}/draft` | Step 1: create a draft (`{action, payload}`) |
| POST | `/api/integrations/{name}/confirm` | Step 2: execute a draft (`{draft_id}`) |
| GET | `/api/integrations/{name}/drafts` | The owner's drafts for that integration |

## Dashboard

The top bar's **Integrations** button opens a drawer with one card
per service: honest status badge, the official API used, the
credentials it needs (and whether each is configured), its workflows,
a **Test connection** button showing the real result, read/search
controls, and draft → confirm controls (payload shown as editable
JSON with a real example per action). No dead buttons, no fake
"Connected" badges.

## Files

- `integrations/base.py` — common interface, credential gating,
  honest status rules, httpx client (egress-proxy aware).
- `integrations/whatsapp.py`, `facebook.py`, `instagram.py`,
  `tiktok.py`, `youtube.py`, `gmail.py`, `drive.py`, `calendar.py`
  — one real official-API client per service.
- `integrations/registry.py` — the eight, in plan §11 order.
- `integrations/service.py` — statuses, last-test records, drafts,
  the draft → confirm flow.
- `backend/main.py` — the `/api/integrations/*` endpoints (owner-only).
- `frontend/` — the Integrations drawer (`integrationsBtn`,
  `openIntegrations` in `app.js`, `.int-card` styles).
- `tests/test_integrations.py` — 27 tests (registry, statuses,
  stubbed live probes, draft → confirm, API auth/errors, Gmail
  boundary, dashboard markers).

## Phase 9 — per-person encrypted API keys (Master Plan 2 v3, §16/§17)

The store Phase 8's report left as "still not wired (Phase 9
decision)" is wired now. One encrypted row per (owner, provider) in
the `api_keys` table (the 16th table — the Phase 8 "15-table pin"
was a Phase 8 scope statement, not a plan rule).

- **Providers:** the eight integrations + `gemini` (the model
  provider). Any other provider name is refused, never stored.
- **Encryption:** AES-256-GCM, reused from
  `security/memory_encryption.py` (master key from
  `UNIQUE_AI_MEMORY_KEY` only, never in the database). A missing or
  invalid master key fails loudly (503) — a key is never stored in
  plaintext.
- **Masked only:** listings carry `••••` + last 4 characters (the
  hint is stored at write time, so listing never decrypts). Key
  values never appear in the database, logs, or API responses.
  Decryption happens only inside `security/api_keys.py`, only to
  hand the value to a provider client at call time.
- **Resolution order:** stored per-person key first, environment
  variable second. Implemented as a request-bound resolver
  (`integrations/base.py: bind_key_resolver`) — it never leaks
  across requests, and with no resolver bound the behaviour is
  exactly the old env-only behaviour.
- **Not mapped (deliberately):** `WHATSAPP_PHONE_NUMBER_ID` is an
  identifier, not a secret; `YOUTUBE_API_KEY` is a read-only,
  non-account-scoped key. Both stay environment-only. The stored
  per-person YouTube key is the OAuth access token.
- **Master Lock:** key store / rotate / delete refuse with 423 while
  locked. Agent contexts are refused outright (403) on every key
  endpoint. Every store / rotate / delete is audited
  (`api_key.stored` / `api_key.rotated` / `api_key.deleted`).
- **Account deletion** removes the stored keys with the account
  (see `documentation/privacy.md`).
- **Dashboard:** Security drawer → "API keys" section (provider
  picker, paste the key, Save / replace, Rotate, Delete per key).

## Phase 9 — the versioned surface (`/api/v1/integrations/*`)

The Phase 3 dashboard uses the versioned surface; the unversioned
`/api/integrations/*` routes are unchanged (Plan 1). Behaviour is
identical, plus the per-person key resolver bound on every call.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/integrations` | All eight + honest-status note |
| GET | `/api/v1/integrations/{name}` | Detail (credentials, workflows, last test) |
| POST | `/api/v1/integrations/{name}/test` | One live connection test |
| POST | `/api/v1/integrations/{name}/read` | A read-only workflow |
| POST | `/api/v1/integrations/{name}/draft` | Step 1: create a draft (executes nothing) |
| POST | `/api/v1/integrations/{name}/confirm` | Step 2: execute a draft |
| GET | `/api/v1/integrations/{name}/drafts` | The owner's drafts for that integration |
| GET | `/api/v1/api-keys` | Stored keys, masked (+ per-provider stored flags) |
| POST | `/api/v1/api-keys` | Store a key (`{provider, value}`) → masked row |
| POST | `/api/v1/api-keys/{provider}/rotate` | Replace a stored key, stamped rotated |
| DELETE | `/api/v1/api-keys/{provider}` | Delete a stored key (env fallback resumes) |

## Phase 9 — model providers (`/api/v1/providers/*`, supplement §2)

The `providers/` package wraps the existing `core_brain/providers`
(mock + Gemini) — a registry, config, model selection, usage
tracking and failure fallback, not a rebuild. `GET
/api/v1/providers` lists every provider with model, capabilities,
configured-ness and key source (per-person-store / environment /
none) — never a key value. `POST /api/v1/providers/chat` answers
through the primary and falls back ONLY to providers that are
available AND authorised; the mock is never an implicit fallback
(unless the operator explicitly lists it in
`UNIQUE_AI_FALLBACK_PROVIDERS`). When no fallback is available the
caller gets the honest provider error (502), never a fabricated
answer. Usage counters are per app instance (they reset on
restart) — see `GET /api/v1/providers/usage`.

## What is UNTESTED (honest)

- **Live provider calls against real accounts** — no credentials for
  any of the eight services exist in this VM, and none may be
  invented, borrowed, or extracted. Every live call is therefore
  stubbed at the client's `_probe` / `_read` / `_mutate` boundary in
  tests, and the shipped state of all eight is `needs-credentials`.
  The owner adds credentials (see the table above) and presses
  **Test connection** in the dashboard to get the first real result.
- **TikTok / YouTube video publishing** — the upload flows are not
  built (see above); they are refused honestly, not faked.
- **Live microphone/speaker checks** do not apply here; the
  verification script (`scripts/verify_integrations.py`) proves the
  shipped behaviour against the real server + real dashboard render.
