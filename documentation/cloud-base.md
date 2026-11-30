# UNIQUE AI — Cloud Base (Master Plan 2 v3, Phase 2)

Phase 2 (reordered per user decision 8: cloud base first, web app/PWA
second) builds the server half of v3 §1 Hybrid, §2 database, §9
client–server split, §12 managed Postgres and §20 free infrastructure.
Branch: `master-plan-2-phase2-cloud-base`. App version 0.9.0.

## 1. Client–server split (v3 §1, §9)

| Side | Owns |
|---|---|
| **Server** | AI orchestration, agents, accounts, shared memory, database, sync, background tasks, scheduling, API integrations, security |
| **Client** (Phase 3 web app/PWA) | UI, personalities, agent selection, voice controls, local settings, offline cache, local tasks, notifications, PWA |

The boundary is the versioned API: **`/api/v1/...`** (see §5). All
existing unversioned `/api/...` routes keep working unchanged — the
v1 surface is additive, never a breaking rename.

**NO secret keys in the client — ever.** The client holds only its
own session token. Verified by `scripts/scan_client_secrets.py`
(clean on 2026-11-29 for `frontend/app.js`, `index.html`,
`styles.css`) and by the T-27 test. The only password-looking code
in the client is the login/register form reading the password the
user types into its own input field — never a literal. `frontend/vendor/`
is third-party MapLibre library code, not our client code.

Placement working basis (amendments §F, user raised no objection):
browser workspaces are **local**, the task engine is **split**
(local execution, cloud coordination via the API).

## 2. Database (v3 §2, §12 — user decision 1)

**PostgreSQL (Neon Free Tier) = central cloud DB. SQLite = local /
offline.** Each does its own separate job.

- Default with no `DATABASE_URL` set: local SQLite, exactly as
  today. Nothing changes for a laptop-only install.
- Set `DATABASE_URL=postgresql://user:password@host:5432/unique_ai`
  (Neon) and the same models/queries run against Postgres — only the
  engine changes (`database/providers.py`). Install the driver first:
  `pip install psycopg2-binary` (pinned in `backend/requirements.txt`).
- **No credentials are committed, and no real Neon account was
  created by this phase** — creating one needs the owner's account.
  The URL comes from the environment only.
- Schema versioning: `database/migrations.py`, table
  `schema_migrations`. v1 = Plan 1 base schema, v2 = Phase 2
  (per-device session columns, `sync_changes`, `sync_queue`,
  `account_deletion_requests`). Migrations are idempotent and
  dialect-aware (Postgres `ADD COLUMN IF NOT EXISTS`, SQLite
  inspector check). Current version: **2**.
- Postgres support is real code (SQLAlchemy dialect, `pool_pre_ping`
  so a sleeping free-tier server's stale connections are detected,
  small pool for Neon's free limits, Postgres-compiled DDL for all
  16 tables) — but it is **tested against SQLite in this VM plus
  SQLAlchemy dialect compilation**. There is **no live Postgres
  server in this VM**, so no live Postgres test is claimed. Live
  Neon verification needs the owner's Neon account + a live test run
  (Phase 11).

## 3. Sync + conflict rules (v3 §2, T-24 / T-27)

Every synced write is recorded in `sync_changes` with a per-entity
version number — the full change history.

- **Ordinary entities: last change wins.** The newest applied row is
  the current state. The superseded payload is PRESERVED (on the new
  row's `loser_payload` and as its own history row) and can be
  restored: `POST /api/v1/sync/restore/{change_id}`.
- **Sensitive entities — NO blind last-write-wins:** `account`,
  `security`, `agent_permissions`, `account_deletion`. A conflicting
  write is stored as `conflicted` (HTTP 409) and changes NOTHING
  until the owner resolves it explicitly
  (`POST /api/v1/sync/conflicts/{id}/resolve` with `keep_new` /
  `keep_old`). Either way the losing payload stays in the history.
- **Offline queue:** work made while offline is queued in
  `sync_queue` and drained in order on reconnect
  (`POST /api/v1/sync/queue/drain`). A queued row ends `applied` or
  `conflicted` — never silently dropped.
- Appliable entity types today: `preference` (upsert) and `memory`
  (create via MemoryService, so AES-GCM encryption still applies).
  Sync `delete` is only supported for preferences; memories are
  deleted through the normal API with explicit confirmation, never
  by sync. Other types are recorded as history only and refused
  with a clear 400.

## 4. Free infrastructure only (v3 §20, user decision 5)

Free stack: Cloudflare Pages/Workers, Neon Free Postgres, Cloudflare
R2 (backups), Gemini Flash-Lite free tier, GitHub, UptimeRobot.
`GET /api/v1/cloud/status` reports each as `configured` or
`needs-credentials` (credential *presence* only — no value is ever
read or returned). With zero credentials configured the server
starts and all local tests pass; cloud features simply stay
unavailable.

**The honest free limits, stated plainly:**
- **NO true 24/7 on the free tier.** Free servers sleep after idle
  time (Render free: ~15 min idle; Neon compute scales to zero
  after ~5 min). A paid server for true 24/7 needs the user's
  explicit approval + budget — never activated here.
- First response after sleep can take up to ~120 s (T-25 threshold).
  `GET /api/v1/cloud/wake?url=…` measures one wake; `cloud/wake.py`
  is the measurement. The full T-25 method (idle past the sleep
  threshold, request, repeat 3×) needs the real deployed host and
  is a Phase 11 live test — Phase 2 proves the measurement, not a
  live wake.
- Cloud-dependent features degrade gracefully with no credentials
  (same "needs-credentials" pattern as the eight integrations).

## 5. Versioned API surface (`/api/v1/...`)

| Endpoint | What it does |
|---|---|
| `GET /api/v1/status` | api_version, app version, database backend + schema version, cloud summary, Master Lock |
| `GET /api/v1/cloud/status` | free-infra position (all six providers) |
| `GET /api/v1/cloud/wake?url=` | measure one server wake (owner-only, http(s) only, ≤120 s) |
| `GET /api/v1/sync/changes` | full change history |
| `POST /api/v1/sync/push` | push one synced write (201 applied / 409 sensitive conflict / 400 unsupported) |
| `POST /api/v1/sync/conflicts/{id}/resolve` | explicit resolution (`keep_new` / `keep_old`) |
| `POST /api/v1/sync/restore/{id}` | restore a superseded version |
| `GET /api/v1/sync/queue`, `POST /api/v1/sync/queue`, `POST /api/v1/sync/queue/drain` | offline queue |
| `GET /api/v1/sessions`, `GET /api/v1/devices` | per-device sessions (T-2) |
| `DELETE /api/v1/sessions/{id}`, `DELETE /api/v1/devices/{id}` | revoke one session / one device |
| `GET /api/v1/account/delete/status` | pending deletion request, if any |
| `POST /api/v1/account/delete/request` | step 1: re-authentication required |
| `POST /api/v1/account/delete/confirm` | step 2: `confirm=true` + re-authentication again |
| `POST /api/v1/account/delete/cancel` | cancel a pending request |

All v1 mutations are owner-only, refused to agent contexts
(`X-Agent-Name`), and refuse with 423 while the Master Lock is on.
Login accepts optional `device_id` / `device_name` to tag the
session with its device (identifiers, not secrets).

## 6. Accounts + security foundation

- **Per-device sessions:** list sessions/devices, revoke one
  session or one whole device (immediate — revoked tokens are
  refused by the existing token check). `last_seen_at` is the last
  login from that device.
- **Account deletion (v3 §23, user decision 2, T-23) — backend only;**
  the UI comes in Phase 3. Two-step: request (password
  re-authentication) → confirm (explicit final approval +
  re-authentication again). A wrong password refuses with 401 and
  deletes nothing; `confirm` absent/false refuses with 400.
- **Retention limits (legal/security records):** on completion the
  user's memories, conversations, preferences, projects, tasks,
  sessions, permissions and WebAuthn credentials are all deleted.
  RETAINED: (a) the deletion-request row itself, anonymised
  (`user_id` → NULL, SHA-256 username hash only) — the record that a
  deletion happened; (b) the security audit trail with `user_id` →
  NULL (event + time only, no personal data — deleting it would erase
  the evidence of the deletion itself); (c) exported backup files
  the owner already holds are NOT touched — the owner deletes those.
- Master Lock works locally too (all v1 mutations honour it);
  TLS notes for deployment: plain HTTP only on loopback, TLS at the
  host/reverse proxy in production. Secrets stay Fernet-encrypted
  via the existing mechanism; every security event is audit-logged.

## 7. Backup + restore (T-38)

- Full source backup = git (every phase is a saved version; a
  previous build restores by checking out its commit).
- DB + config backup: `scripts/cloud_backup.py` —
  `backup --out FILE` (encrypted full-app envelope + `git_head` +
  `schema_version` provenance), `verify --in FILE` (decrypt +
  validate, no changes), `restore --in FILE --confirm`
  (`--mode merge` default / `replace`). An encrypted backup restores
  ONLY with the correct `UNIQUE_AI_SECRET_KEY` (no back door).
  Tested end-to-end in `tests/test_phase2_cloud_base.py` (backup →
  wipe → restore → data intact; wrong key fails).
- See also `documentation/backup-recovery.md`.

## 8. Checks done in Phase 2 (read-only)

### Old Render site — technical check (user decision 6, direction)
- `https://unique-ai-n4p3.onrender.com` — **HTTP 200 in 0.52 s** on
  2026-11-29 ~18:04 Muscat (read-only status/headers check only;
  nothing changed, deleted or redeployed). Served via Cloudflare in
  front of Render; page `last-modified: Sat, 31 Oct 2026`; the old
  Urdu front ("Unique AI — آپ کا ذاتی اردو AI اسسٹنٹ") is still
  served. The site is UP and awake at check time — which says
  nothing about its sleep behaviour under idle load (that needs the
  T-25 live test on the deployed host).
- Verdict for the Phase 2 record: the site is reachable and
  preserved, but **no upgrade/migration decision is made here** —
  whether it is suitable for the new system (decision 6: upgrade if
  suitable, else a separate new place) is a build/deployment
  decision for the web-app phase, with the user's say-so. Nothing
  was changed on it.

### Moji capability check (user decision 4)
- Recorded from the verification report (no Moji capability document
  exists anywhere reachable — the only "Moji" hits are the plan
  documents themselves and old cron archives; every other hit is the
  substring in "emoji"). **Nothing new was invented here.**
- What CAN be checked from this VM: Moji demonstrably authors the
  system (Plan 1 code + docs + 362 tests in this VM). What CANNOT be
  checked from here: any Moji capability against a spec (none
  exists), live behaviour on his Chromebook (wake word, live voice
  chain, Electron packaging, live integrations), or a local build via
  Moji's browser — **Muse's browser cannot open localhost**
  (proven 2026-11-22 and 2026-11-26, cloud VM and device extension).
- Muse is a builder, not a host: no hosting, 24/7 server, or PWA
  distribution is offered — the free stack (Cloudflare/Neon/Render)
  is the host. The decision-4 check still needs (a) a written
  capability checklist and (b) his laptop. No feature is sacrificed
  to Moji's limits; if it cannot meet all requirements, an
  alternative platform is used (decision 4).

## 9. What Phase 2 does NOT do (open items)

- **Per-person encrypted API-key store: NOT wired up — KNOWN GAP,
  NOT built here, and STILL not wired up after Phase 3 (2026-11-29).**
  Verification finding (§9): `encrypt_secret` is never called for API keys; keys are env-only (`GEMINI_API_KEY`);
  no Secret model, no API-key endpoints. The Phase 3 dashboard says
  so on screen (Settings → "Not yet built"). This is a Phase 9 decision
  item. Do not treat env-only keys as the finished design without
  his decision.
- **Live Postgres / live cloud: NOT verified here.** No Neon
  account, no live Postgres server, no deployed host in this VM.
  Postgres is dialect-compiled + driver-installed; live Neon + live
  wake (T-25 full method) need his account + Phase 11.
- **Account-deletion UI:** backend only; UI in Phase 3. — **DONE in
  Phase 3** (Account screen, two-step flow; see
  `documentation/web-pwa.md` §2).
- **Moji capability check: STILL open after Phase 3 (2026-11-29).**
  No Moji capability document exists anywhere reachable; the check
  still needs (a) a written capability checklist and (b) his laptop.
  Nothing about Moji was invented in Phase 2 or Phase 3.
- **V3-4 (size <1 GB):** working basis is TARGET, not hard gate
  (amendments §F) — not re-decided here.
- **V3-10 (placement):** working basis is workspaces local + task
  engine split (amendments §F) — not re-decided here.

## 10. What remains for Phase 3 (web app / PWA)

Per the reordered plan (decision 8): the web application + PWA and
interface — Chromebook-first PWA, dashboard per v3 §25, account
deletion UI, client offline cache + offline queue UI, sync UI
(conflict resolution + restore screens), per-device session UI,
cloud-status display (including the honest free-tier sleep limits),
and the PWA install/distribution path. Phase 3 builds on the
`/api/v1` surface defined here and must not re-invent it.
