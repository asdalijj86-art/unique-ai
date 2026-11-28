# Core Brain + AI provider interface — UNIQUE AI (Master Plan 1, Phase 3, plan §8)

## What it is

The Core Brain (`core_brain/`) is the central reasoning and orchestration
system. One chat turn runs in four steps:

1. **Understand** — route the message to an intent (`core_brain/intent.py`).
   LLM-backed when a real provider is configured (the model classifies the
   message as JSON); deterministic keyword rules otherwise — and as the
   fallback whenever the LLM classification fails. A failed classification
   never fails the request.
2. **Plan** — break the request into subtasks with dependencies and an
   owning agent per step (`core_brain/planning.py`). Simple requests stay
   one step (no unnecessary seven-way split, plan §4). Multi-step
   requests ("…then…", numbered steps, one step per line) become one
   subtask per step, each depending on the previous one.
3. **Use tools** — run the steps that name a tool (`core_brain/tools.py`
   registry): read a document, run owner-authorized code. A tool failure
   is recorded on the step and the turn continues — it never pretends the
   tool ran.
4. **Answer** — call the provider with the plan + tool results as
   context, with **retry + backoff** (2 attempts per provider) and
   **fallback to the next configured provider**. If every configured
   provider fails, the API returns **502** — an honest failure, never a
   fabricated answer.

## Provider interface

`core_brain/providers/base.py` defines `BaseProvider`: `chat()`,
`stream()`, `model`, and capability flags (`vision`, `streaming`). The
brain talks only to this interface, so providers change by configuration,
never by code changes.

| Provider | Real? | Needs | Vision | Streaming |
|---|---|---|---|---|
| `mock` (default) | **No — test-only** | nothing | no | yes (word chunks) |
| `gemini` | **Yes** | `GEMINI_API_KEY` | yes | yes |

### Pointing it at Gemini (real AI)

```bash
export UNIQUE_AI_PROVIDER=gemini
export GEMINI_API_KEY="your-own-key"   # never commit it, never paste it in chat
# optional:
export UNIQUE_AI_GEMINI_MODEL="gemini-2.5-flash"   # default model
export UNIQUE_AI_FALLBACK_PROVIDERS="mock"         # NOT recommended in production
```

Or put the same lines in `.env` (gitignored). Then restart the backend
and check `GET /api/brain/providers` — `gemini` should show
`"active": true, "configured": true`. Without a key, Gemini reports
`"configured": false` and any call fails with a setup hint instead of
pretending to work.

**Implementation note:** the Gemini provider uses plain REST calls with
`httpx` (already a pinned dependency) against
`generativelanguage.googleapis.com/v1beta` (`generateContent` /
`streamGenerateContent`), with the key sent in the `x-goog-api-key`
header (never in the URL, so it never lands in logs). The official SDK
was deliberately not added: the REST surface used here is small and
stable, and an extra SDK would add a second client to maintain.

### The mock provider

Deterministic, offline, needs no key. Every reply starts with
`[MOCK — test-only, not real AI]` so a mock answer can never be mistaken
for a real model answer. It is the default so the backend stays runnable
without an API key, and it is what the test suite uses.

**Never configure the mock as a production fallback.** A silent fallback
to fake answers would violate the project's no-lie rule. The fallback
chain (`UNIQUE_AI_FALLBACK_PROVIDERS`) is empty by default for exactly
this reason — the brain only falls back to providers you explicitly
configured.

## API

Both endpoints need the same owner bearer token as `/api/auth/*`.

- `GET /api/brain/providers` — lists every provider: name, model, which
  one is active, whether it is configured, and its capability flags.
  **Never includes any API key** (only a `configured: true/false` boolean).
- `POST /api/brain/chat` — body `{"message": "...", "conversation_id": null,
  "persona": "unica"}` (`persona` is `"unica"` or `"unique"`).
  Returns the answer, the detected intent, the provider that answered,
  the plan (steps + dependencies), the created subtasks (agent-task rows),
  and the tools used. The conversation, both messages, and one
  `agent_tasks` row per plan step are persisted in SQLite.

## Tools, documents, images, code execution

- **Tool registry** (`core_brain/tools.py`): register + call tools with
  typed arguments; bad arguments fail loudly with `ToolError`.
- **Documents** (`core_brain/documents.py`): plain-text / Markdown only,
  path must stay inside the repo directory (no `..` traversal), 1 MB cap.
- **Images** (`core_brain/images.py`): via the provider's vision
  capability. On a provider without vision (e.g. the mock) it raises an
  honest "unsupported by the current provider" error.
- **Code execution** (`core_brain/code_exec.py`) — exact limits:
  owner-only; allow-list of `python3 --version` and `python3 -c <code>`
  only; `shell=False` (shell metacharacters are inert data); 10 s default
  timeout (max 30 s); minimal environment (no API keys inherited);
  stdout/stderr capped at 10,000 chars. `python3 -c` runs arbitrary
  Python as the app user, so this is "authorized code execution by the
  owner", **not** a sandbox — true sandboxing is out of scope for
  Phase 3 and is not claimed.

## What is NOT tested here (UNTESTED)

- **Live Gemini calls.** This VM has no `GEMINI_API_KEY`, so no real
  Gemini request has ever run from this code. The REST mapping, error
  handling, and streaming parser are written against Google's documented
  API but are unverified against the live service. Verify on a machine
  with a key before relying on it: set `UNIQUE_AI_PROVIDER=gemini` +
  `GEMINI_API_KEY`, then `POST /api/brain/chat` with a real question and
  confirm a non-mock answer.
- **Streaming against live Gemini** (same reason as above).

## Running

```bash
# backend (mock provider — no key needed)
.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000
# tests
.venv/bin/pytest tests/ -q
```
