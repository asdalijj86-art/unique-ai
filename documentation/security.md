# Security + Master Lock (Master Plan 1, Phase 13, plan §12)

Everything in this document is implemented and tested — see
`tests/test_security.py` (29 tests), `tests/security/` (29 further
tests: `test_memory_encryption.py`, `test_memory_migration.py`,
`test_memory_integrity.py`, `test_api_lock.py`), and
`scripts/verify_security.py` (51 live behaviour/render checks, all
passing). The security audit fix (Defect 1: AES-256-GCM memory
encryption; Defect 2: API Lock through Master Lock) is documented in
"Memory encryption" and "API Lock" below.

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
   that lives only in the environment (Phase 2); long-term memory
   content is AES-256-GCM-encrypted with a key that lives only in
   the environment (audit fix, Defect 1 — the database holds
   ciphertext only); WebAuthn private keys never leave the
   authenticator. A database dump alone lets nobody log in, decrypt
   a secret, read a memory, or pass a biometric check.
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
| Master Lock (423) | `_mutating_owner` dependency on every mutating route; `security/lock.py` `require_unlocked()` inside `AgentService.create_task`, `run_web_search` and `TaskEngine.distribute`; the voice WebSocket closes with code 4423 while locked. This IS the API Lock — see "API Lock (Implemented through Master Lock)" below; there is no separate `api_lock` module. |
| Memory encryption (AES-GCM) | `security/memory_encryption.py` + `EncryptedMemoryText` in `database/models.py` — ciphertext in the DB, plaintext only in the app; see "Memory encryption" below |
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
  `memory.import`, `memory.export`, `memory.backup`,
  `memory.encryption_migrated` (Phases 5, 13; audit fix)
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

## Memory encryption (AES-256-GCM) — security audit fix, Defect 1

The original security order was "Encrypted Memory (AES-GCM)" +
"API Lock". The first half was NOT met before this fix: API keys
were Fernet-encrypted (`security/secrets.py`, correct for secrets),
but `memories.content` was plaintext in the database — readable in
any database dump — and backup encryption did not encrypt live
database memory. This section is the fix, implemented as Route (A):
real AES-GCM memory encryption, not a documentation change.

### Memory Encryption

Long-term memory content is encrypted with **AES-256-GCM**
(`AESGCM` from Python's `cryptography` library) and stored as a
versioned token in the `memories` table:

```
mem-v1:<base64url nonce, 12 bytes>:<base64url ciphertext + auth tag>
```

- A fresh unique secure-random nonce is generated for **every**
  encryption and never reused — two identical memories encrypt to
  different ciphertexts.
- Encryption happens on save and decryption only in the authorized
  application layer (`EncryptedMemoryText` in `database/models.py`):
  the database holds ciphertext only; AI chat, memory search,
  recall and every related feature see readable text exactly as
  before, and the user sees readable text normally.
- Search is decrypt-then-match inside the memory service
  (`memory/service.py`): rows are decrypted by the ORM on load and
  ranked with the existing scoring (title hit 3, content hit 1).
  Decrypted memory is not cached unnecessarily.
- Memory content is never logged, and never appears in error
  messages or API responses.

### Secrets Encryption

API keys and other secrets stay **Fernet**-encrypted
(`security/secrets.py`, unchanged). The split is deliberate and
documented:

| Data | Mechanism |
|---|---|
| Long-term memory (`memories.content`) | AES-256-GCM (`security/memory_encryption.py`) |
| API keys / secrets | Fernet (`security/secrets.py`) |

Fernet secrets are NOT converted to AES-GCM — that would need a
separate formal migration.

### Key Management

- The master key NEVER lives in the database. It comes ONLY from
  the environment variable `UNIQUE_AI_MEMORY_KEY` — a
  base64-encoded 32-byte key (AES-256). Generate one with:
  `python -c "from security.memory_encryption import generate_memory_key; print(generate_memory_key())"`
  and put it in `.env` (gitignored) as
  `UNIQUE_AI_MEMORY_KEY=<key>`. Also documented in `.env.example`
  and `documentation/configuration.md`.
- The key is never committed to git, never written to a file by the
  code, never put in logs, error messages or API responses, and
  production access is limited to the server environment.
- NO silent fallback to plaintext: when the key is missing or
  invalid, writes raise `MemoryKeyMissingError` and reads of
  encrypted rows raise `MemoryEncryptionError` (HTTP 503 with a
  safe message) — the app fails loudly instead of storing plaintext
  or showing empty data.
- Rotation-ready: `UNIQUE_AI_MEMORY_PREVIOUS_KEY` (optional, same
  format) is tried as a decryption fallback, so changing the key
  must not lose data — read with the old key, re-encrypt with the
  new key (`memory/migration.py: rekey_memories`). Procedure:
  1. set `UNIQUE_AI_MEMORY_KEY` to the new key and
     `UNIQUE_AI_MEMORY_PREVIOUS_KEY` to the old key;
  2. run the rekey (reads with the old key, writes with the new);
  3. verify every row decrypts under the new key alone, then remove
     the previous-key variable.
- Lost key: WITHOUT the key, encrypted memory CANNOT be recovered.
  There is no back door. Recovery is: restore from the
  pre-migration backup (Fernet-encrypted, taken before the
  migration — see "Migration" below), which holds the plaintext
  export; or, for rows written after the migration, there is no
  recovery — keep the key safe.

### Integrity Protection

- Authentication is AES-GCM itself: any tampering with the
  ciphertext OR the auth tag makes decryption fail
  (`InvalidTag` → `MemoryEncryptionError`).
- An unknown encryption version (e.g. a future `mem-v2:` token the
  code does not know) is rejected safely — never decrypted as if it
  were a known format.
- On encrypt/decrypt failure the app never silently shows empty
  data and never stores plaintext.

### Migration

`memory/migration.py` + `scripts/migrate_memory_encryption.py`:

1. **Backup first**, using the existing backup service
   (`make_backup` — Fernet-encrypted when `UNIQUE_AI_SECRET_KEY`
   is set). One backup file per user is written before any row is
   touched; the migration refuses to run without a key at all.
2. Every old plaintext `memories.content` row is identified by a
   raw-SQL scan (bypassing the ORM, which would hide the
   plaintext/ciphertext distinction) and encrypted in place with
   AES-GCM. Only the `content` value changes — id, relations,
   dates, owner and metadata are preserved.
3. **Idempotent**: already-encrypted rows are recognised by their
   `mem-v1:` prefix and left untouched; re-running the migration
   never corrupts them.
4. Per-record success/failure is recorded; one bad row never
   aborts the rest. The system recognises a partially-migrated
   state at all times: legacy plaintext rows stay readable through
   the ORM until they are migrated.
5. After migration, a raw scan verifies **ZERO plaintext memory
   records remain**.
6. **Rollback**: restore the memories section from the
   pre-migration backup file
   (`rollback_memories_from_backup` — memories only; conversations,
   preferences, projects and tasks are untouched).

Run it with:
` .venv/bin/python scripts/migrate_memory_encryption.py [--user-id N] [--backup-dir DIR]`
(`--scan-only` reports the raw scan without migrating; exit code 0
only when zero plaintext rows remain and no row failed).

Out of scope, deliberately: conversation messages
(`conversation_messages.content`) are NOT part of this fix and stay
plaintext, as are agent tasks and every other table — memory only.

Tests: `tests/security/test_memory_encryption.py` (checks 1–7),
`tests/security/test_memory_migration.py` (checks 8–10 + backup,
rollback, rekey), `tests/security/test_memory_integrity.py` (checks
11–15). All 15 spec checks pass.

## API Lock (Implemented through Master Lock) — audit fix, Defect 2

The original security order was "API Lock". No separate `api_lock`
implementation exists — and none was built. The Master Lock
(`security/lock.py`: `lock_app` / `unlock_app` /
`require_unlocked`) IS the working mechanism, so the fix is name +
docs + audit, NOT a parallel system:

- **Master Lock is the central emergency-stop mechanism and acts as
  the API Lock.** While it is on, protected mutations return HTTP
  423; unlocking restores authorized operations. No separate
  `api_lock` module is required.
- **Audit** (verified by `tests/security/test_api_lock.py`, route
  introspection + a 25-call live sweep): every mutating route in the
  app depends on `_mutating_owner` (the Master Lock guard), except
  the explicitly exempt set — authentication (`/api/auth/*`, which
  must work while locked or the owner could never log in to unlock),
  the lock controls themselves (`emergency-stop` / `unlock`), and
  biometric verification (`authenticate begin/complete`, which
  verifies rather than changing state). Lock state is checked
  server-side on every request, not only in the frontend — a direct
  API call with no frontend involved is refused with 423 while
  locked. Read-only APIs behave per the current security policy
  (reads still work while locked).
- **Naming**: throughout the docs and the dashboard it is referred
  to as "Master Lock (API Lock)". It is marked Implemented because
  all protected-endpoint tests pass.
- `security/lock.py` is UNCHANGED by this fix.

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

## Cloud base additions (Master Plan 2 v3, Phase 2)

- **Per-device sessions** (`security/devices.py`, `/api/v1/sessions`,
  `/api/v1/devices`): login accepts optional `device_id` /
  `device_name`; the owner lists sessions/devices and revokes one
  session or one whole device (immediate). Token hashes are never
  returned. See `documentation/cloud-base.md` §6.
- **Account deletion** (`security/account_deletion.py`,
  `/api/v1/account/delete/*`): two-step — request (password
  re-authentication) → confirm (explicit final approval +
  re-authentication again). Wrong password = 401, nothing deleted;
  missing `confirm=true` = 400. Deleted: memories, conversations,
  preferences, projects, tasks, sessions, permissions, WebAuthn
  credentials. **Retained:** the anonymised deletion-request record
  (username hash only) and the audit trail with `user_id` → NULL.
  Exported backup files are NOT touched. Backend only — the UI
  comes in Phase 3.
- **Sync conflicts** (`database/sync.py`): sensitive entities
  (`account`, `security`, `agent_permissions`,
  `account_deletion`) are never overwritten by last-write-wins — a
  conflicting write is stored as `conflicted` (HTTP 409) until the
  owner resolves it explicitly.

## Phase 9 additions (Master Plan 2 v3, §16/§17/§23; supplement §2/§5)

- **Per-person encrypted API keys** (`security/api_keys.py`,
  `database.models.ApiKey`, `/api/v1/api-keys/*`): one AES-256-GCM
  row per (owner, provider) — the eight integrations + `gemini`.
  Masked listings only; values never in the DB, logs or responses.
  Resolution order is stored-key-first, environment-second
  (`integrations/base.py: bind_key_resolver`). Master Lock gates
  mutations (423); agent contexts are refused outright (403).
  Account deletion removes the stored keys with the account.
- **Versioned security status** (`GET /api/v1/security/status`):
  Master Lock state + Emergency Stop availability + live session
  counts + audit summary (total + 5 most recent) + the full
  per-agent permission matrix + honest biometric state
  (`platform_authenticator: "not-checked"` — only the browser can
  probe it). `GET /api/v1/security/audit` is the versioned audit
  view; `DELETE /api/v1/security/sessions/{id}` revokes a session
  from the security surface (alias of `DELETE
  /api/v1/sessions/{id}`).
- **Tool registry endpoint** (`GET /api/v1/tools`, supplement §5):
  every tool with name, purpose, input/output schema, permission
  requirement, timeout and test case. Enforcement stays on the call
  path (`POST /api/v1/controller/tools/{tool}/call`): an agent
  without the tool's permission is blocked with 403 + a
  `tool.denied` audit row; `run_code` is owner-only; every call,
  denial, failure and timeout is audited. The registry itself is
  unchanged (`agents/tool_registry.py`) — Phase 9 only exposes it
  on the versioned surface.
- **Model provider registry** (`providers/`, `GET
  /api/v1/providers*`, supplement §2): common interface (already
  `core_brain/providers/base.py`), registry, config, model
  selection, usage tracking, failure fallback to available +
  authorised alternatives only. The mock is never an implicit
  fallback. No provider capability is claimed unverified —
  `describe()` reports only declared capabilities + configured-ness.
- **Privacy export + deletion scan** (`security/privacy.py`,
  `GET /api/v1/privacy/export`, `GET
  /api/v1/privacy/deletion/scan`): see
  `documentation/privacy.md`. The deletion flow itself is
  unchanged (`/api/v1/account/delete/*`); the stored-key rows are
  now counted in its deleted summary. The export also lists the
  owner's pending integration drafts, honestly labelled in-memory
  (dropped on restart) — never executed by exporting.
- **Camera privacy (T-20, v3 §15)** (`frontend/app.js`
  `openCamera`, top-bar **Camera** button): the camera opens only
  when the user taps Start (`getUserMedia({video: true, audio:
  false})`, browser permission each time). The video element is
  mounted but INVISIBLE (1×1, opacity 0, `aria-hidden`) — the
  user's own picture never shows on screen; only the "📷 کیمرہ
  لائیو" label and the Stop button are visible while it runs. The
  camera stops on Stop, on drawer close/change, and when the tab is
  hidden (ported from the old app's camera-look rule — it must
  never run without its visible LIVE indicator). There is NO
  capture path in this phase: no canvas, no MediaRecorder, no
  photo/video save or upload. Saving or uploading would need the
  user's explicit permission first, and that step is not built yet
  — stated in the drawer itself.
- **Backup & recovery (T-38)** is unchanged code
  (`security/backup.py`, `/api/security/backup` +
  `/api/security/restore`) — Phase 9 re-verifies the round trip on
  the versioned surface instead of rebuilding it: backup → wipe →
  restore (merge) returns the data intact; a restore with the wrong
  backup id is refused; restore refuses under the Master Lock (423).

## Files

- `security/permissions.py` — permission set, capability map,
  storage, enforcement helpers
- `security/lock.py` — Master Lock state (preferences-backed) + audit
  — this IS the API Lock (see "API Lock (Implemented through Master
  Lock)" above); no separate `api_lock` module exists or is needed
- `security/memory_encryption.py` — AES-256-GCM memory encryption
  (`encrypt_memory` / `decrypt_memory` / `is_encrypted` /
  `get_encryption_version`, key from `UNIQUE_AI_MEMORY_KEY` only)
- `security/backup.py` — full-app backup/restore envelopes
- `security/webauthn.py` — WebAuthn ceremonies + minimal CBOR codec
- `database/models.py` — `AgentPermission`, `WebAuthnCredential`
  (created by `init_db`/`create_all`; no migration needed),
  `EncryptedMemoryText` on `Memory.content` (ciphertext at rest; the
  column stays `Text`, so no schema migration is needed)
- `memory/migration.py` + `scripts/migrate_memory_encryption.py` —
  backup-first, idempotent plaintext→AES-GCM migration, raw-scan
  verification of zero plaintext, memories-only rollback, rekey
- `memory/service.py` — import dedup compares decrypted content in
  Python (ciphertext cannot be equality-compared); commits unwrap
  SQLAlchemy's `StatementError` back to the clean memory error
- `backend/main.py` — `/api/security/*`, lock guard
  (`_mutating_owner`), agent-context guards, confirmation gates,
  audit call sites; memory key/tamper errors map to HTTP 503
- `frontend/app.js` / `index.html` / `styles.css` — Security drawer
  (Master Lock button, audit trail, backup/restore, permissions
  matrix, biometric status), lock banner, close-all via the new
  endpoint. Phase 9 adds the drawer's **API keys** section (store /
  rotate / delete per provider, masked only) and the top bar's
  **Privacy** drawer (export, retention, deletion flow).
- `providers/registry.py` — model provider registry (supplement §2):
  config, model selection, usage tracking, authorised-only fallback.
- `security/api_keys.py` — per-person encrypted API-key store
  (Phase 9). `security/privacy.py` — full privacy export +
  post-deletion scan (Phase 9).
