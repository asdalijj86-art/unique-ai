# Backup + Recovery — UNIQUE AI (Master Plan 1, Phase 14)

How to back the app up, what a backup contains, how to restore it,
and what to do when something is lost. The honest limits are stated
first — a backup that cannot be restored is worse than no backup.

## 1. Taking a full backup

In the dashboard: **Security → Backup & restore → Download backup**
(or `GET /api/security/backup` with the owner token). It returns one
JSON envelope:

```json
{
  "format": "unique-ai-full-backup",
  "version": 1,
  "id": "<backup id — needed to restore>",
  "created_at": "<UTC timestamp>",
  "encrypted": true,
  "memory": { "...": "..." },
  "agent_permissions": { "...": "..." },
  "preferences": [ "..." ],
  "integrations": [ "..." ],
  "security": { "master_lock_note": "..." }
}
```

Save the downloaded file somewhere safe **outside this machine**
(a USB stick, a second computer, cloud storage you trust). A backup
that lives only on the same disk as the app dies with that disk.

**Command-line alternative (Master Plan 2 v3, Phase 2, T-38):**
`scripts/cloud_backup.py` — `backup --out FILE` writes the same
envelope plus source provenance (`git_head`, `schema_version`);
`verify --in FILE` checks it decrypts + validates without changing
anything; `restore --in FILE --confirm` restores it (`--mode merge`
default / `replace`). Full source backup is via git (every phase is
a saved version). See `documentation/cloud-base.md` §7.

- **Encrypted (`"encrypted": true`)** when `UNIQUE_AI_SECRET_KEY`
  is set — the whole document is Fernet-encrypted. This is the
  normal case.
- **Plaintext (`"encrypted": false`)** when no key is set. The app
  says so honestly in the envelope; it never pretends an unencrypted
  backup is encrypted. Set the key (see
  `documentation/installation.md` §3) and take a new backup.

## 2. What a backup contains — and what it does NOT contain

**Contains** (everything needed to rebuild the app on a fresh install):

- **Memory** — the Phase 5 export document: memories, conversations,
  messages, preferences, projects, agent tasks.
- **Agent permissions** — all seven agents × all six permissions.
- **Voice settings** — the `voice.*` preference rows.
- **Preferences** — all other preference rows, except anything that
  smells like a secret: keys containing `secret`, `token`,
  `password`, `api_key`, `apikey` or `private` are filtered out
  before the document is built (`security/backup.py`).
- **Integration metadata** — WHICH integrations are configured and
  which credential *names* they need (e.g. `WHATSAPP_ACCESS_TOKEN`
  is configured) — never credential VALUES.
- **A note of whether the Master Lock was on** — informational only.
  A restore never silently locks or unlocks the app.

**Does NOT contain:**

- **No credential values, ever.** Credentials live only in
  environment variables on the server and are never stored in the
  database, so there is nothing secret to leak through a backup.
  After a restore on a new machine you must set the same env vars
  again (see `documentation/configuration.md`).
- **No passwords or session tokens.** You will need to register/log
  in again on a fresh install; the owner account is recreated by
  the first registration.
- **No workspace browser profiles** (`~/.unique-ai/workspaces/`),
  no downloaded voice models (Piper/Whisper caches), no Playwright
  Chromium. Those are re-downloaded / rebuilt on first use.
- **No database file itself.** The backup is a portable document,
  not a copy of `database/unique_ai.db`. (If you want a raw copy of
  the database as well, copy the `.db` file while the backend is
  stopped — it is a plain SQLite file. Keep it as private as the
  backup: it holds the same memories.)

## 3. Restoring a backup

Restore needs **two things**: the backup file AND an explicit
confirmation **plus the backup's own id** — so a restore can never
happen by accident or from the wrong file.

Dashboard: **Security → Backup & restore → Restore**, paste/attach
the backup, pick the mode, confirm. Or via the API:

```bash
curl -X POST http://127.0.0.1:8000/api/security/restore \
  -H "Authorization: Bearer TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"backup": { ...the whole envelope... }, "mode": "merge",
       "confirm": true, "backup_id": "<the envelope id>"}'
```

**Modes — stated explicitly, no silent default:**

- `"merge"` (default) — adds what is missing; existing memories,
  conversations and permissions are kept. Imported items are counted
  per section; duplicates are skipped and counted as `skipped`.
- `"replace"` — wipes the owner's memory + permissions first, then
  imports everything from the backup. Use it only when you mean to
  throw the current state away.

A restore without `confirm: true`, or with the wrong `backup_id`,
is refused (400) and nothing changes. Every restore is written to
the audit log (`security.backup_restored`).

The full round-trip is proven by the tests
(`tests/test_security.py::test_full_backup_round_trip_merge`,
`test_full_backup_restore_replace`) and by
`scripts/verify_final.py` (backup → wipe a memory → restore →
the memory is back).

## 4. If the secret key is lost — read this first

**Honest answer: encrypted backups cannot be decrypted without the
secret key. There is no back door, no master password, and no way to
recover the key from the app.** That is the point of the encryption.

What that means in practice:

- A backup with `"encrypted": true` taken under a lost key is
  **unreadable forever**. Keep the key somewhere safe and separate
  from the backups — e.g. written on paper in a drawer, or in a
  password manager. Losing both the key and the live database means
  losing the memories.
- The live app keeps working without the key only until it needs to
  encrypt/decrypt something — then it raises an error instead of
  silently storing plaintext.
- **If you still have the live database** (`database/unique_ai.db`)
  but lost the key: the memories, conversations and preferences in
  the database are still readable (only *secrets* are encrypted with
  the key). Set a NEW key, re-enter the integration credentials
  (they were encrypted with the old key and cannot be decrypted),
  and take a fresh backup under the new key.
- **If you lost both the key and the database:** the memories are
  gone. The only recovery is a plaintext backup (`"encrypted":
  false`) if one was ever taken, or the memory export
  (`GET /api/memory/export`, see §5).

## 5. Memory export / import (the lighter path)

For day-to-day copies of just the memory (no permissions, no voice
settings), use the memory export instead of a full backup:

- **Export:** `GET /api/memory/export` (dashboard: Quick controls →
  Export memory (JSON)). Versioned JSON document (`v1`).
- **Import:** `POST /api/memory/import` with the document, `mode`
  `merge` or `replace`, and per-section counts in the response.
  Import merges by title + persona for memories and re-links
  conversations.

The full backup's `memory` section IS this export document, so the
two paths are compatible.

## 6. Suggested routine

- **Weekly:** take a full backup from the Security drawer, save it
  off the machine, and check the file opens (it is JSON; an
  encrypted one starts with the Fernet token, not readable text —
  that is expected).
- **Before any big change** (upgrade, moving to a new machine,
  freeing disk space on the laptop): take a backup first, and
  confirm the restore works on a throwaway copy before deleting
  anything. The verify script proves the round-trip on every run.
- **Keep the secret key apart from the backups.** A backup and its
  key in the same folder is one theft away from useless encryption.
