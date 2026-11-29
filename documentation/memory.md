# Shared Memory System (Master Plan 1, Phase 5, plan §9)

One memory system shared by UNIQUE and UNICA, stored in the Phase 2
SQLite database (`database/` models, SQLAlchemy). No new database, and
the old app's memory vault / JSON stores are **never touched** — the new
build gets its own SQLite memory only; the old data stays exactly where
it is (see "What is NOT migrated" below).

## Where the code lives

- `memory/service.py` — `MemoryService` + `export_memory` /
  `make_backup` / `import_memory`. All memory logic lives here.
- `memory/__init__.py` — public exports.
- `database/models.py` — `Memory` (now with an optional `project_id`
  link), `Conversation`, `ConversationMessage`, `Preference`,
  `Project`, `AgentTask`, `AuditLog`.
- `database/session.py` — `init_db()` also applies a tiny SQLite-only
  migration: databases created before Phase 5 gain the `project_id`
  column on `memories` via `ALTER TABLE` (nullable, existing rows
  unaffected).
- `core_brain/brain.py` — `CoreBrain.chat(..., memory_context=...,
  recalled_memories=..., recent_context=...)`; the result reports
  `recalled_memories` and `recent_turns`.
- `core_brain/providers/mock.py` — the test-only mock echoes recalled
  context in its answer, proving the recall reached the provider call.
- `backend/main.py` — the `/api/memory/*` routes and the recall wiring
  inside `POST /api/brain/chat`.

## What is stored where

| Kind | Table | Notes |
|---|---|---|
| Short-term memory | `conversation_messages` | The recent turns of a conversation. The brain already persists every turn as a user + assistant message; `MemoryService.recent_context(conversation_id, turns=6)` reads the last 6 turns back. No duplicate short-term rows are written. |
| Long-term memory | `memories` | `kind` = `note` / `learning` / `preference` / `fact` (the legacy Phase 2 kinds `short_term` / `long_term` are still valid at the service layer so existing rows keep working; the API only creates the four long-term kinds). `content` is stored **AES-256-GCM-encrypted at rest** (audit fix, Defect 1) — the database holds ciphertext only (`mem-v1:<nonce>:<ciphertext+tag>`), the app always sees plaintext. See "Memory encryption at rest" below. |
| Conversation history | `conversations` + `conversation_messages` | List + full retrieve via the API. |
| User preferences | `preferences` | Key/value, one row per user+key. `active_persona` lives here too (Phase 4). |
| Project memory | `memories` with `project_id` | A note linked to a project (`kind="note"`). |
| Agent task history | `agent_tasks` | One row per brain plan step (Phase 3); queryable by agent and status. |

### Persona scoping

A memory's `persona` is `"unique"`, `"unica"` or `"shared"`. A shared
row is visible to both personas; a per-persona row is visible only to
that persona. Recall and search always apply this scope. Conversations
are shared context: either persona can continue a conversation the
other started.

## Search behaviour

LIKE-based ranked search over long-term memories **and** conversation
messages — **not** FTS5, deliberately: an FTS5 virtual table needs a
shadow table kept in sync, and it is SQLite-only, while the plan
requires the same code to work against PostgreSQL later by changing
only `DATABASE_URL`. LIKE works unchanged on both.

- Query and text are tokenised (Unicode-aware, so Urdu words work),
  stopwords are dropped (so "What is the capital of France?" never
  recalls a memory just because it also contains "the"), and matching
  is exact or substring for 3+ letter tokens (so "mango" finds
  "mangoes").
- Scoring is deterministic: title hit = 3 points, content hit = 1.
  Ties break newest-first.
- `GET /api/memory/search?q=…` returns `{"memories": [...],
  "messages": [...]}` with a `score` on every hit.
- `recall_long_term(query, persona, limit=5)` (what the brain calls)
  returns only long-term memories visible to that persona, ranked the
  same way; with no usable query tokens it returns the most recent
  memories.

## How the brain uses memory

On every `POST /api/brain/chat` the backend:

1. recalls up to 5 long-term memories matching the message (for the
   answering persona, shared + own),
2. reads the last 6 turns of the conversation as short-term context,
3. passes both into the provider call as system-prompt context,
4. returns `recalled_memories` (id, persona, kind, title, content)
   and `recent_turns` in the response, so the caller can see exactly
   what was recalled.

With the mock provider the recalled text is echoed in the answer
(`(Recalled context used: …)`); a real provider uses the same context
to answer from it. Live Gemini recall is **UNTESTED** in this VM (no
API key — never invent or request one).

## API

All `/api/memory/*` endpoints need a bearer token **and the owner
account** (non-owner → 403, no token → 401). Unknown IDs → 404, bad
input → 400.

| Endpoint | What it does |
|---|---|
| `GET /api/memory?persona=&kind=&limit=` | List long-term memories, newest first |
| `POST /api/memory` | Create a note/learning/fact (`{"content", "kind", "persona", "title"}`) → 201 |
| `PATCH /api/memory/{id}` | Edit title/content/kind/persona |
| `DELETE /api/memory/{id}` | Delete (audited, `memory.delete`) → `{"deleted": id}` |
| `GET /api/memory/search?q=…&persona=&limit=` | Ranked search over memories + messages |
| `GET /api/memory/conversations` | History list (message count + last message) |
| `GET /api/memory/conversations/{id}` | Full conversation with messages |
| `GET /api/memory/preferences` | All preferences |
| `PUT /api/memory/preferences/{key}` | Set one preference (`{"value": …}`) |
| `GET /api/memory/projects/{id}/notes` | Notes attached to a project |
| `POST /api/memory/projects/{id}/notes` | Attach a note to a project → 201 |
| `GET /api/memory/agent-tasks?agent=&status=&limit=` | Past agent tasks, newest first |
| `GET /api/memory/export` | Full JSON export (audited, `memory.export`) |
| `GET /api/memory/backup` | Backup envelope (see below) |
| `POST /api/memory/import` | Restore (`{"mode": "merge"\|"replace", "data": {...}}` or `{"backup": {...}}`) |

Memory create/update/delete are written to the audit log
(`memory.create` / `memory.update` / `memory.delete`).

## Export / backup / import format

Export document (`format: "unique-ai-memory-export"`, `version: 1`):

```json
{
  "format": "unique-ai-memory-export",
  "version": 1,
  "exported_at": "2026-11-29T…Z",
  "memories": [{"id": 1, "persona": "shared", "kind": "fact", "title": "Fruit",
                "content": "The user likes mangoes.", "project_id": null,
                "created_at": "…", "updated_at": "…"}],
  "conversations": [{"id": 1, "persona": "unica", "title": "Mango chat", "created_at": "…", "updated_at": "…"}],
  "messages": [{"id": 1, "conversation_id": 1, "role": "user", "content": "…", "created_at": "…"}],
  "preferences": [{"key": "theme", "value": "dark-navy"}],
  "projects": [{"id": 1, "name": "Garden", "description": "…", "created_at": "…", "updated_at": "…"}],
  "agent_tasks": [{"id": 1, "agent_name": "ORION", "title": "…", "status": "done", "payload": "…", "result": "…", "created_at": "…", "updated_at": "…"}]
}
```

Backup envelope (`format: "unique-ai-memory-backup"`, `version: 1`):
when `UNIQUE_AI_SECRET_KEY` is configured the export document is
Fernet-encrypted (Phase 2 `security/secrets.py`) and the envelope is
`{"encrypted": true, "data": "<Fernet token>"}`; when no key is
configured the backup is plaintext JSON and the envelope says
`"encrypted": false` **honestly** — encryption is never claimed when it
did not happen. Import accepts either shape (plaintext export or either
backup envelope); an encrypted backup without a configured key fails
with 503 and a plain message, it is never silently imported as empty.

Import is deterministic and reports per-section counts:

```json
{"mode": "merge",
 "counts": {"memories": {"imported": 3, "skipped": 0}, "conversations": {"imported": 1, "skipped": 0}, "...": {}},
 "skipped_reasons": []}
```

- **`merge`** (default): rows that already exist are skipped (memories
  by persona+kind+title+content+project, messages by
  conversation+role+content, projects by name, agent tasks by all
  fields); preferences are upserted by key; conversations are matched
  by title+persona so imported messages re-link to the right
  conversation. Importing the same file twice changes nothing the
  second time.
- **`replace`**: the user's existing memories, conversations (+messages),
  preferences, projects and agent tasks are deleted first, then
  everything in the file is imported. The `active_persona` preference
  is preserved across a replace, so a restore never silently switches
  persona. Users, sessions and audit logs are never touched by import.

## Memory encryption at rest (security audit fix, Defect 1)

Long-term memory content is stored **AES-256-GCM-encrypted**
(`security/memory_encryption.py`, `EncryptedMemoryText` in
`database/models.py`): the `memories` table holds ciphertext only
(`mem-v1:<nonce>:<ciphertext+tag>`, fresh random nonce per write);
the application layer always sees plaintext, so search, recall,
export and chat work exactly as before. The key comes only from
`UNIQUE_AI_MEMORY_KEY` in the environment — a missing key fails
loudly instead of storing plaintext. API secrets stay
Fernet-encrypted (`security/secrets.py`): Memory = AES-256-GCM,
API Secrets = Fernet. Conversation messages are OUT of scope and
stay plaintext. Legacy plaintext rows stay readable until the
migration encrypts them: run
`.venv/bin/python scripts/migrate_memory_encryption.py` (backup
first, idempotent, verifies zero plaintext rows remain; see
`memory/migration.py` and `documentation/security.md` for the key
rotation and lost-key recovery procedures). Tests:
`tests/security/test_memory_encryption.py`,
`tests/security/test_memory_migration.py`,
`tests/security/test_memory_integrity.py` (all 15 spec checks).

## What is NOT migrated from the old app

Nothing. The old app's memory (localStorage encrypted vault in the
browser + server JSON files under the old `server/data/`) is **not
read, not copied, not converted and not deleted** by this phase. The
new SQLite memory starts empty; if the user ever wants old notes or
learnings carried over, that is an explicit, separate decision — export
them from the old app first and import the JSON here. The old
`client/` + `server/` directories are untouched by Phase 5.

## Tests

- `tests/test_memory.py` — service unit tests (store/recall, scoping,
  search, edit/delete + audit, preferences, project notes, agent task
  history, export/import merge + replace, encrypted + plaintext backup).
- `tests/test_memory_api.py` — API tests for every endpoint incl.
  auth-required (401), non-owner (403), 404/400 paths, export/import
  round-trip.
- `tests/test_brain_recall.py` — brain unit test (mock echoes recalled
  memory) + API test (chat recalls a stored memory and reports it;
  turns persist as short-term memory).
- `tests/security/test_memory_encryption.py` — AES-256-GCM unit tests
  (ciphertext in DB, exact round-trip, unique nonces, tamper/wrong-key/
  no-key rejection, version + rotation).
- `tests/security/test_memory_migration.py` — plaintext migration,
  idempotency, partial-migration readability, backup + rollback, rekey.
- `tests/security/test_memory_integrity.py` — search/recall, brain chat
  over encrypted memory, per-user isolation, no content in logs,
  backup/restore round-trips.
- `tests/security/test_api_lock.py` — Master Lock (API Lock): locked
  mutations → 423, unlock restores, route introspection proving no
  protected endpoint bypasses the lock.

Run: `.venv/bin/python -m pytest tests/ -q`
