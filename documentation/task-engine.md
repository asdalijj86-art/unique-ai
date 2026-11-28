# Task Distribution Engine (Master Plan 1, Phase 7, plan §4)

The central task management and distribution engine: it understands
the user's request, divides complex work into subtasks, assigns them
by agent availability and workload, lets agents help one another,
tracks progress and dependencies, reassigns failed tasks, combines
the results into one final answer, and shows which agent is doing
which task — without a seven-way split for simple requests.

## Where the code lives

- `task_engine/engine.py` — `TaskEngine`: understand → divide →
  assign → run → combine. The whole engine.
- `task_engine/__init__.py` — public exports.
- `database/models.py` — the `distributed_tasks` table (one row per
  user request handed to the engine) and the Phase 7 columns on
  `agent_tasks` (see "Schema" below).
- `database/session.py` — `init_db()` migrates pre-Phase-7 databases
  (adds the four new `agent_tasks` columns; `distributed_tasks` comes
  from `create_all`).
- `backend/main.py` — the tasks API (below).
- `core_brain/intent.py` + `core_brain/planning.py` — understanding
  and planning (Phase 3; the engine drives them, it does not replace
  them).
- `agents/service.py` — workload counts (`open_task_count`) and the
  shared brain execution the engine builds on.

## Schema (Phase 7 change — documented)

**New table `distributed_tasks`:** `id`, `user_id`, `request` (the
user's words), `intent` (the Core Brain intent), `status`
(`running` → `done` / `partially_failed` / `failed`), `combined_answer`
(the single final answer), timestamps.

**New columns on `agent_tasks`** (all nullable / defaulted, so old
rows are untouched; a genuine pre-Phase-7 database was migration-
tested — see `tests/test_task_engine.py::test_init_db_migrates_pre_phase7_database`):

| Column | Meaning |
|---|---|
| `distributed_task_id` | Link to the parent `distributed_tasks` row (NULL = a standalone agent task from Phases 3/6). |
| `step_index` | Position in the parent's plan (0-based). |
| `depends_on` | JSON list of step indices that must finish `done` before this subtask may run, e.g. `"[0]"`. |
| `attempts` | How many times the engine ran this subtask: 1 normally, 2 when it was reassigned once after a failure, 0 when it was skipped because a dependency failed. |

No other table changed. The subtask rows ARE `agent_tasks` rows, so
they appear in the normal agent task history
(`GET /api/memory/agent-tasks`, `GET /api/agents/{name}/tasks`) and
count toward the workload that later distributions see.

## How distribution works

`TaskEngine.distribute(request, persona="unica", is_owner=True)`:

1. **Understand.** The request is classified by the Core Brain intent
   router (`core_brain/intent.py` — LLM-backed with a real provider,
   deterministic rules otherwise) and planned by
   `core_brain/planning.py` (`plan_for`): one step for a simple
   request; one step per part, chained with `depends_on`, for a
   multi-part request ("… then …", numbered steps, `;`-separated
   parts), each step routed to its own specialist by default. A plan
   step labelled with a persona instead of an agent (a greeting plans
   to UNICA) is executed by ORION, the general agent — subtasks are
   agent work.
2. **Decide assignments up front, from one workload snapshot.**
   Workload is the live count of open `agent_tasks` rows (`pending` /
   `running` / `reassigned`) per agent, read from SQLite through
   `AgentService.open_task_count` — never from memory. The snapshot
   is taken BEFORE any subtask row of this request exists, so the
   request's own rows never count as load against its later steps,
   and each assignment increments the working counts, so two steps do
   not pile onto the same least-loaded agent.
3. **Persist.** The parent `DistributedTask` row (`running`) and one
   `agent_tasks` row per step (`pending`, with `distributed_task_id`,
   `step_index`, `depends_on`, `attempts=0`) are committed before
   anything runs. The audit log records `task_engine.distribute`.
4. **Run in plan order.** A step runs only after every step in its
   `depends_on` list is `done`. A step whose dependency failed is
   marked `failed` WITHOUT being run — result: "Skipped: dependency
   step N … did not finish. No result was fabricated for this step."
   (attempts stays 0).
5. **Run one subtask** through the Core Brain under its assigned
   agent (`brain.chat(title, agent=…)` — the same brain, tools and
   provider chain UNIQUE/UNICA use). Status transitions, all
   persisted: `pending` → `running` → `done` (brain's answer as
   `result`) or `failed` (the honest error as `result`).
6. **Combine.** The parent row's `combined_answer` lists every
   subtask under its agent — `"[ORION] <title>: <result>"` — with
   failed subtasks listed as `FAILED — <reason>`. Nothing is silently
   dropped. Parent status: `done` (all subtasks done),
   `partially_failed` (at least one done, at least one failed),
   `failed` (none done). Audited as `task_engine.complete`.

## The workload rule

The specialist leads a step when it is free (0 open tasks) or is
still the least-loaded agent; otherwise the step goes to the
least-loaded capable agent. Every agent can do everything (plan §3),
so "capable" is every agent — the choice is purely workload. Ties
are broken in roster order (ORION, NOVA, PIXEL, ATLAS, NEXUS,
QUANTUM, CHRONOS), with the specialist preferred on a tie.

Examples (all test-covered in `tests/test_task_engine.py`):

- ORION idle → a research step stays with ORION.
- ORION has 3 open tasks, everyone else 0 → the research step goes
  to NOVA (first idle agent in roster order).
- ORION has 1 open task, everyone else 2 → ORION keeps the step
  (busy, but still least-loaded).
- A two-step request with both specialists busy spreads the steps
  across two idle agents instead of piling both onto one helper.

## The failure / reassign rule (agents helping one another)

When a subtask fails:

1. It is retried **once**, with a **different agent** — the
   least-loaded agent other than the one that just failed (the failed
   agent never gets the same subtask back). The row goes `failed` →
   `reassigned` (new agent, `reassigned_from=<old>` appended to the
   payload so the helper sees who had it) → `running` → `done` or
   `failed`. Audited as `task_engine.subtask_reassign`.
2. If the retry also fails, the subtask is marked `failed` honestly,
   with BOTH failures named in its result — "Task failed on first
   attempt (ORION): …; and on reassignment (NOVA): …. No result was
   fabricated." — and the combined answer lists it as FAILED.

A provider failure is never papered over with a made-up answer: a
`done` row means the brain actually answered.

## The simple-request rule

A simple request is exactly **ONE subtask, ONE agent** — never a
seven-way split. Proven by
`tests/test_task_engine.py::test_simple_request_is_one_subtask_one_agent`
("What is the capital of France?" → 1 subtask, ORION) and by the live
check (see "Live verification" in the phase report). A greeting is
also one subtask (under ORION — see §"How distribution works" step 1).

## Progress

`progress_for(subtasks)` — `{"total", "done", "failed", "percent"}` —
is computed from the persisted subtask rows, so `GET /api/tasks/{id}`
always reports the stored truth. Per-subtask status:
`pending` → `running` → `done` / `failed` (with `reassigned` in
between when it moves agent).

## API

All endpoints need a bearer token. Distribution is **owner-only**
(non-owner → `403`); reads need any authenticated user and are
scoped to the caller's own distributed tasks (another user's id →
`404`, never a leak).

### `POST /api/tasks/distribute` — owner-only

```json
{ "request": "research solar panels then write python code to compare prices then remind me tomorrow to buy them",
  "persona": "unica" }
```

`persona` omitted → `unica`. Runs the request through the engine
(synchronously — see "Honest limits") and returns `200` with the
finished distributed task:

```json
{
  "id": 1, "request": "research solar panels …",
  "intent": "write_code", "status": "done",
  "combined_answer": "Combined answer for: research solar panels …\n\n[ORION] research solar panels: [MOCK …] …",
  "progress": { "total": 3, "done": 3, "failed": 0, "percent": 100 },
  "subtasks": [
    { "id": 1, "distributed_task_id": 1, "step_index": 0,
      "agent_name": "ORION", "title": "research solar panels",
      "status": "done", "depends_on": [], "attempts": 1,
      "payload": "capability=research; distributed_task_id=1; step=0",
      "result": "[MOCK — test-only, not real AI] …" },
    { "...": "step 1 (NEXUS, depends_on [0]) …" },
    { "...": "step 2 (CHRONOS, depends_on [1]) …" }
  ]
}
```

Empty / missing request, unknown persona, or a request over 10000
characters → `400`. No token → `401`. Non-owner → `403`. Note the
response is `200` even when the parent status is `failed` or
`partially_failed` — the failure is IN the response (per-subtask
`FAILED` entries), the same way a single-agent task returns `200`
with `status: failed` instead of an HTTP error.

### `GET /api/tasks/{id}`

One distributed task with its subtasks + progress — the same shape
as the distribute response. Unknown id (or another user's id) →
`404`. No token → `401`.

### `GET /api/tasks?limit=`

Distributed tasks, newest first, each with progress + subtasks.
No token → `401`.

## Honest limits (UNTESTED / not built here)

- **Execution is synchronous inside the `distribute` call.** There
  is NO background worker or queue yet: a distributed task only runs
  while its API call is executing. What IS real: the parent row and
  every subtask row are persisted in SQLite before, during and after
  the run, with real status transitions, so progress is queryable
  afterwards via `GET /api/tasks/{id}`. Queued/background execution
  (a worker that picks up `pending` distributed tasks, live progress
  while they run) is not built in this phase.
- **Live Gemini distribution is UNTESTED** — this VM has no Gemini
  API key (never invent or request one). All execution tests and the
  live check run against the labelled mock provider; the code path
  (provider chain, retry + fallback, `BrainError` → `failed` row) is
  identical for a real provider, but a live Gemini run has not been
  observed.
- **No live browser workspaces yet** — that is Phase 8. Subtasks run
  through the brain/tools, exactly as single-agent tasks do in
  Phase 6; no workspace is claimed to exist.

## What Phase 8 still adds (not built here)

- **Phase 8 — live browser workspaces (plan §5):** seven independent
  Playwright + Chromium workspaces, one per agent, with live activity,
  tabs, progress and logs. The engine already records which agent
  does which subtask, so a workspace view can show a subtask's live
  work under its agent — but nothing in this phase opens a browser.
- **Queued / background execution:** a worker that runs distributed
  tasks asynchronously, so `POST /api/tasks/distribute` can return
  immediately with `status: running` and progress can be polled.
- **Parallel subtasks:** steps with no dependency between them
  currently run one after another (synchronous, in plan order);
  independent steps could run concurrently once a worker exists.
  Dependencies are already recorded on every row, so the ordering
  rules will not change.
