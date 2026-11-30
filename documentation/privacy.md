# Privacy — data export, retention, account deletion
(Master Plan 2 v3, Phase 9 — v3 §23, T-23)

## What you can do

| Action | Where | What happens |
|---|---|---|
| Export all my data | Privacy drawer → "Download my data (JSON)", or `GET /api/v1/privacy/export` | One readable file (JSON + a human-readable summary on top): memories, conversations + messages, preferences, projects, agent tasks, distributed tasks, sessions, devices, agent permissions, stored API keys (**masked only** — key values are never exported), sync history, your audit events, deletion-request history, and pending integration drafts (labelled in-memory — dropped on restart). Exporting is audited (`privacy.export`). |
| See the retention statement | Privacy drawer (shown first), or `GET /api/v1/privacy/retention` | The exact retention text below. |
| Delete my account | Privacy drawer or Account drawer, two steps | Step 1: request — your password is checked (identity verification). Nothing is deleted yet; you can cancel any time. Step 2: confirm — your password is checked AGAIN and you must tick the explicit approval box. Only then is anything deleted. Wrong password = 401, nothing deleted. Missing approval = 400. |
| Verify a deletion | `GET /api/v1/privacy/deletion/scan` (optionally `?request_id=…`) | Post-deletion scan: proves no personal row remains. Returns `clean: true` only when nothing personal is left. |

## Retention statement (shown in the product, before deletion)

> When you delete your account, everything personal is removed:
> memories, conversations and messages, preferences, projects,
> agent tasks, distributed tasks, sessions, agent permissions,
> stored API keys, sync history and queued sync work, and biometric
> (WebAuthn) credentials. Kept afterwards, by design: (1) the
> anonymised record that a deletion happened (username hash only, no
> name); (2) the security audit trail with the user id removed (event
> names and times only, no personal data) — deleting it would erase
> the evidence of the deletion itself; (3) backup files you already
> downloaded (outside the database) are not touched — delete those
> yourself.

## What deletion removes, in full

The confirm step counts every table it deletes and returns the
summary (`{deleted: {table: count}, retained: [...]}`):

memories, conversations (and their messages), preferences,
projects, agent tasks, distributed tasks, sessions, agent
permissions, stored API keys, sync changes, sync queue, WebAuthn
credentials, and the user row itself. The audit trail is kept but
anonymised (`user_id` → NULL); the deletion-request row is kept but
anonymised (username hash only). Exported backup files outside the
database are never touched by deletion.

## The post-deletion scan (T-23)

`GET /api/v1/privacy/deletion/scan` finds the completed deletion
request (or the one named by `request_id`) and checks that no
personal row for that user remains anywhere: the user row itself
(matched by username hash, since the name is gone), and every
personal table for orphaned rows pointing at a user that no longer
exists. Only the two retained items above may remain — anything
else is reported in `remaining` and makes `clean: false`. A scan
with no completed deletion request is a 404, not a fake "clean".

## Honest limits

- The scan can attribute orphaned rows only by user id. A row
  orphaned by an older, unrelated data problem would show up in
  `remaining` as an orphan count — that is reported honestly, not
  hidden, and it does not mean the deletion itself failed. Because
  the scan counts ALL orphan rows globally, such a pre-existing
  orphan makes `clean: false` even when the deletion itself was
  perfect.
- The export contains what is IN the database. Studio documents
  live as files on disk (Phase 8) and are listed by the export only
  through the memory/project records that reference them; the files
  themselves are not copied into the export. The owner deletes
  exported and studio files themselves.
- Two-device sync, live PostgreSQL/Neon and the Chromebook PWA
  install are out of scope for this phase's verification (see the
  Phase 9 report).

## API

All endpoints are owner-only; agent contexts are refused (403).

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/privacy/export` | Full personal-data export (JSON + summary) |
| GET | `/api/v1/privacy/retention` | The retention statement |
| GET | `/api/v1/privacy/deletion/scan` | Post-deletion verification scan |
| GET | `/api/v1/account/delete/status` | Pending deletion request, if any |
| POST | `/api/v1/account/delete/request` | Step 1: request (password re-authentication) |
| POST | `/api/v1/account/delete/confirm` | Step 2: explicit final approval + re-authentication |
| POST | `/api/v1/account/delete/cancel` | Cancel a pending request |

## Files

- `security/privacy.py` — `export_all_user_data`,
  `verify_deletion`, `RETENTION_STATEMENT`.
- `security/account_deletion.py` — the two-step deletion
  (request → confirm), now including stored API keys in the
  deleted counts.
- `backend/main.py` — `/api/v1/privacy/*` + the
  `/api/v1/account/delete/*` endpoints.
- `frontend/app.js` / `index.html` — Privacy drawer
  (`privacyBtn`, `openPrivacy`): retention first, export button,
  two-step deletion flow with consequences shown first.
- `tests/test_phase9_integrations_security.py` — T-23: export
  completeness, deletion refuses without re-authentication and
  without explicit approval, full deletion removes the data, the
  post-deletion scan is clean, and a deleted username can never
  log in again.
