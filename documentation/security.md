# Security + Master Lock (Master Plan 1, Phase 13, plan §12)

Everything in this document is implemented and tested — see
`tests/test_security.py` (29 tests) and `scripts/verify_security.py`
(51 live behaviour/render checks, all passing).

## Threat model, in plain terms

UNIQUE AI runs on the owner's own computer and holds the owner's
memory, conversations, files and integration credentials. The threats
it defends against are:

1. **Someone else using the app.** The owner account (password,
   argon2id-hashed, Phase 2) is the only account that can change
   anything. A second, non-owner account can look at the roster and
   chat, but every owner-only endpoint answers 403.
2. **An agent going rogue or being tricked.** Agents do the work, but
   they never own the controls: an agent cannot change its own
   permissions, cannot touch any `/api/security/*` endpoint, cannot
   switch the persona, change settings, or disable security. Any such
   attempt is refused (403) and written to the audit trail.
3. **A stolen database file.** Session tokens are stored as SHA-256
   hashes only (Phase 2); secrets are Fernet-encrypted with a key
   that lives only in the environment (Phase 2); WebAuthn private
   keys never leave the authenticator. A database dump alone lets
   nobody log in, decrypt a secret, or pass a biometric check.
4. **A mistake — the owner's own.** Destructive actions need an
   explicit confirmation (`confirm: true`, and a `window.confirm` in
   the dashboard), and a restore needs the backup's own id as well.
   Nothing destructive happens from a single stray click or call.
5. **Something going wrong right now.** The Master Lock stops
   everything in one action and keeps it stopped until the owner
   unlocks it — even across a backend restart.

What this does NOT protect against: someone with the owner's
password and physical access to the unlocked computer; malware on
the machine itself; or the owner pasting a secret into a chat. The
app cannot see those, and it does not claim to.

## What is enforced where

| Control | Where it is enforced |
|---|---|
| Owner-only endpoints | `_current_owner` dependency in `backend/main.py` (401 no token, 403 non-owner) |
| Master Lock (423) | `_mutating_owner` dependency on every mutating route; `security/lock.py` `require_unlocked()` inside `AgentService.create_task`, `run_web_search` and `TaskEngine.distribute`; the voice WebSocket closes with code 4423 while locked |
| Agent permissions | `security/permissions.py` — checked in `AgentService.create_task` / `run_web_search`, in `TaskEngine` (per-subtask, with reassign to a permitted agent), in the workspace navigate/search routes (the workspace's agent), and in integration draft/confirm (agent context) |
| Agent-context ban | `_reject_agent_context` / `_agent_permission` in `backend/main.py` — any request carrying an `X-Agent-Name` header is refused (403 + `security.agent_refused` audit row) on every `/api/security/*` endpoint, persona switch, settings, and chat |
| Confirmation | `confirm: true` required on: memory delete (`?confirm=true`), conversation delete, workspace close-all, permission changes, emergency stop, unlock, backup restore (plus the backup's `backup_id`), biometric credential removal |
| Audit | `security/audit.py` `write_audit_log` — see the event list below |

## Agent permissions

Six permissions, defined in `security/permissions.py`:

| Permission | What it allows |
|---|---|
| `browse` | Open pages and search the web in the agent's own workspace |
| `send_publish` | Send or publish through an integration (always behind draft → confirm) |
| `files` | Read and write the owner's files and memory |
| `integrations` | Use an integration at all — read, draft and confirm |
| `voice` | Speak / use the voice conversation system |
| `tasks` | Run agent tasks — coding, data analysis, scheduling |

Every agent holds every permission by default (plan §3: names are
specialties, not restrictions). The owner revokes/grants them in the
Security panel or via `POST /api/security/agents/{agent}/permissions`
(`confirm: true` required). Capabilities map onto permissions so the
task engine can enforce them: `research`/`web_search` → `browse`,
`social_media` → `send_publish`, `files_documents` → `files`,
`coding`/`data_analysis`/`scheduling` → `tasks`.

Enforcement behaviour: a refused action gets HTTP 403 and a
`security.permission_denied` audit row. In the task engine a refused
subtask is retried once with a permitted agent (agents helping one
another); if nobody holds the permission, the subtask fails honestly
and the combined answer says so — no result is fabricated.

## Audit logs

Every sensitive action writes one row to `audit_logs`:

- `auth.register`, `auth.login_success`, `auth.login_failure`,
  `auth.logout` (Phase 2)
- `persona_switch` (Phase 4)
- `memory.create/update/delete`, `memory.conversation_delete`,
  `memory.import`, `memory.export`, `memory.backup` (Phases 5, 13)
- `agent.task_create/complete/fail/reassign`,
  `task_engine.distribute/subtask_complete/subtask_fail/subtask_reassign/complete`
  (Phases 6–7)
- `integration.test/read/draft_created/confirmed` (Phase 12)
- `workspace.navigate/search/close/close_all` (Phase 13)
- `voice.settings_changed`, `settings.preference_changed` (Phase 13)
- `security.permissions_changed`, `security.permission_denied`,
  `security.agent_refused`, `security.backup_created`,
  `security.backup_restored`, `security.emergency_stop`,
  `security.unlocked`, `security.biometric_enrolled/verified/removed`
  (Phase 13)

Read them at `GET /api/security/audit?event=<event>&user_id=<id>&limit=50&offset=0`
(owner-only; newest first; `total` included for pagination), or in
the dashboard Security panel / Notifications drawer. Audit rows are
never deleted by the app — there is no delete endpoint for them.

## Secure backup + restore

- `GET /api/security/backup` — the full-app backup: memory
  (memories, conversations, messages, preferences, projects, agent
  tasks), agent permissions, voice settings, and integration metadata
  (which integrations are configured and which credential names they
  need). **Credential values are never included** — credentials live
  as environment variables on the server and are never stored in the
  database, so there is nothing secret to leak. The envelope is
  Fernet-encrypted when `UNIQUE_AI_SECRET_KEY` is set
  (`"encrypted": true`); with no key it is honestly plaintext
  (`"encrypted": false`), never claimed otherwise. The older
  `GET /api/memory/backup` (memory only) still works unchanged.
- `POST /api/security/restore` — needs `{"backup": <envelope>,
  "mode": "merge"|"replace", "confirm": true, "backup_id": <the
  envelope's own id>}`. `merge` adds what is missing; `replace`
  wipes the owner's memories, conversations, preferences, projects,
  agent tasks and agent-permission rows first (the `active_persona`
  preference is preserved, as in the Phase 5 import) and then
  imports everything. A restore never locks or unlocks the app, and
  it never restores integration credentials — re-add those as
  environment variables. Both backup creation and restore are
  audited.

## Master Lock / global emergency stop

`POST /api/security/emergency-stop` (`confirm: true`, owner-only):

1. closes all seven agent workspaces (`WorkspaceManager.close_all()`),
2. engages the lock — the task engine starts no new task, and every
   mutating API refuses with HTTP 423 until unlocked,
3. writes the `security.emergency_stop` audit row.

The locked state lives in the `preferences` table
(`security.locked`, `security.locked_at`, `security.locked_by`), so
it **survives a backend restart** — a restart never silently
unlocks the app. Reads still work while locked (dashboard status,
audit trail, backup download); the only mutations allowed are
re-asserting the stop and unlocking. `POST /api/security/unlock`
(`confirm: true`) restores service and is audited
(`security.unlocked`). The dashboard shows a red banner across the
top while locked, with an Unlock button, and the right panel's
Security status reads "ON — changes locked".

## Biometrics (optional second factor)

WebAuthn platform authenticator (fingerprint / face / PIN) as an
optional second factor for the owner — see
`security/webauthn.py`. The flow:

1. Sign in with the password (as usual).
2. Security panel → "Enrol this device's authenticator" — the
   browser creates a P-256 keypair in the platform authenticator;
   the server stores only the credential id, the public key and the
   signature counter. **No biometric data ever reaches the server.**
3. "Verify" — the authenticator signs a fresh server challenge; the
   server verifies the challenge, the origin, the RP ID hash, the
   user-present flag, the ECDSA signature and the signature counter
   (a counter that goes backwards means a cloned authenticator).

Configuration: `UNIQUE_AI_RP_ID` (default `localhost` — correct for
the desktop app on localhost:5000) and `UNIQUE_AI_ALLOWED_ORIGINS`
(default `http://localhost:5000,http://127.0.0.1:5000,http://localhost:8000,http://127.0.0.1:8000`).
A ceremony from any other origin is refused.

Honest limits (read this before trusting it):

- Whether a platform authenticator EXISTS can only be probed in the
  browser (`PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable()`).
  The server reports enrolled credentials only; the dashboard shows
  the browser's real answer. In this VM's headless Chromium there is
  no authenticator, so the dashboard honestly reports **"not
  supported on this device"**.
- **Live biometric verification on a real device is UNTESTED** in
  this VM (no authenticator hardware, no fingerprint/face sensor).
  The ceremony code IS unit-tested end to end with locally built
  authenticator responses signed by a real P-256 key
  (`tests/test_security.py`: registration `none` + `packed`
  attestation, assertion verification, counter-regression and
  forged-signature rejection, challenge single-use/expiry).
- Biometrics are a second factor, not a password replacement: there
  is deliberately no passwordless login from a bare assertion — an
  assertion only verifies after a password login.
- Only ES256 / P-256 keys and attestation formats `none` and
  `packed` (self-attestation) are supported; other formats are
  refused with a clear error. No new dependency was introduced —
  CBOR is decoded by the small codec in `security/webauthn.py`
  (`cbor2`/`fido2`/`webauthn` are not installed in this VM).

## API reference (all owner-only unless noted)

| Endpoint | Method | Notes |
|---|---|---|
| `/api/security/status` | GET | Lock state + `emergency_stop_available` |
| `/api/security/emergency-stop` | POST | `{confirm: true}`; works while locked |
| `/api/security/unlock` | POST | `{confirm: true}`; works while locked |
| `/api/security/audit` | GET | `?event=&user_id=&limit=&offset=` |
| `/api/security/agents` | GET | All seven agents + permission definitions |
| `/api/security/agents/{agent}/permissions` | GET/POST | POST needs `{permissions: {...}, confirm: true}` |
| `/api/security/backup` | GET | Full-app encrypted backup envelope |
| `/api/security/restore` | POST | `{backup, mode, confirm: true, backup_id}` |
| `/api/security/biometrics` | GET | RP id, enrolled credentials, `platform_authenticator: "not-checked"` |
| `/api/security/biometrics/register/begin` | POST | Creation options + server challenge |
| `/api/security/biometrics/register/complete` | POST | Verifies + stores the credential |
| `/api/security/biometrics/authenticate/begin` | POST | Request options + server challenge |
| `/api/security/biometrics/authenticate/complete` | POST | Verifies the assertion, updates the counter |
| `/api/security/biometrics/{credential_id}` | DELETE | `?confirm=true` |
| `/api/workspaces/close-all` | POST | `{confirm: true}` |
| `/api/memory/conversations/{id}` | DELETE | `?confirm=true` |

Status codes: 401 no/invalid token, 403 non-owner / revoked
permission / agent-context attempt, 400 missing confirmation or bad
input, 404 unknown agent/credential/conversation, 423 Master Lock
on, 409 (integrations only, unchanged).

## Files

- `security/permissions.py` — permission set, capability map,
  storage, enforcement helpers
- `security/lock.py` — Master Lock state (preferences-backed) + audit
- `security/backup.py` — full-app backup/restore envelopes
- `security/webauthn.py` — WebAuthn ceremonies + minimal CBOR codec
- `database/models.py` — `AgentPermission`, `WebAuthnCredential`
  (created by `init_db`/`create_all`; no migration needed)
- `backend/main.py` — `/api/security/*`, lock guard
  (`_mutating_owner`), agent-context guards, confirmation gates,
  audit call sites
- `frontend/app.js` / `index.html` / `styles.css` — Security drawer
  (Master Lock button, audit trail, backup/restore, permissions
  matrix, biometric status), lock banner, close-all via the new
  endpoint
