# Seven Agents (Master Plan 1, Phase 6, plan §3)

Seven fully capable agents, permanently:

| Agent | Specialty (default lead) | Specialty capability |
|---|---|---|
| **ORION** | Research | `research` |
| **NOVA** | Web Search | `web_search` |
| **PIXEL** | Social Media | `social_media` |
| **ATLAS** | Files and Documents | `files_documents` |
| **NEXUS** | Coding and Programming | `coding` |
| **QUANTUM** | Data Analysis | `data_analysis` |
| **CHRONOS** | Scheduling and Tasks | `scheduling` |

## The equal-capabilities rule (plan §3, binding)

A name is a **default specialty, not a restriction**. Every agent
exposes the SAME seven capabilities — research, web search, social
media, files/documents, coding, data analysis, scheduling — through
the one shared tool registry (`core_brain/tools.py`) and the Core
Brain. The rule is structural, not a promise in a docstring:
`AgentDefinition.capabilities` is always the full tuple, and
`AgentDefinition.can_execute(capability)` is `True` for every
(capability, agent) pair. The specialty only decides who leads a task
when nobody names an agent.

Proof: `tests/test_agents.py::test_equal_capabilities_every_agent_runs_every_capability`
runs all 7 agents × all 7 capabilities (49 real runs through the
mock-provider brain) and every pair finishes `done`; the API test
`test_create_task_any_capability_under_any_agent` proves the same
through HTTP (NEXUS runs a scheduling task, PIXEL runs a research
task).

## Where the code lives

- `agents/roster.py` — the roster (names, specialties, descriptions),
  the seven capability types, default routing
  (`agent_for_capability`, `agent_for_intent`), and validation. It
  imports nothing from `core_brain`/`personalities`/`memory`, so the
  planner and the personas can import it without an import cycle. It
  is the single source of truth for agent names;
  `personalities/definitions.py` `AGENT_NAMES` lists the same seven
  in the same order.
- `agents/service.py` — `AgentService`: dispatch, execution,
  status/workload, history, reassign (handoff).
- `agents/__init__.py` — public exports.
- `core_brain/planning.py` — plan steps route to the right specialist
  by default (see below); `core_brain/brain.py` — `CoreBrain.chat(…
  agent=…)` runs a turn under any named agent.
- `backend/main.py` — the agents API (below).
- `database/models.py` — the `agent_tasks` table (unchanged from
  Phase 2; `status` now also uses `reassigned`).

## How a task runs

`AgentService.create_task(agent, title, detail, capability)` (or
`dispatch(...)`):

1. Validates the agent name, the title (non-empty, ≤ 256 chars) and
   the capability (one of the seven; omitted → the agent's specialty).
2. Writes one `agent_tasks` row (`pending`; the capability + detail go
   in `payload` — the row IS the shared context).
3. Runs it **synchronously through the Core Brain** — the same brain,
   shared tool registry and provider chain UNIQUE/UNICA use — with
   `agent=<that agent>`, so the plan steps carry that agent.
4. Writes the outcome back: `done` with the brain's answer as
   `result`, or `failed` with the honest error text. A `done` row
   means the brain actually answered; a provider failure is a
   `failed` row, never a fabricated answer. Every create/complete/
   fail is written to the audit log (`agent.task_create`,
   `agent.task_complete`, `agent.task_fail`).

Status transitions, all persisted: `pending` → `running` → `done` |
`failed`. (`reassigned` is set by a handoff — see below.)

## Dispatch

- `dispatch(title, detail, capability, agent_name)` — `agent_name`
  given → that agent runs it, whatever the capability is.
  `agent_name` omitted → the specialist for `capability` runs it.
  Both omitted → the title is classified and the matching specialist
  runs it.
- `dispatch_by_capability(capability, title, detail)` — default
  routing only: the specialist for that capability.
- `create_task(agent_name, …)` — explicit agent + capability.

## Status and workload

An agent is `working` when it has at least one open task, `idle`
otherwise. Open means status in `pending` / `running` /
`reassigned` (a reassigned task is still owed work, by its new
agent). Counts come from the `agent_tasks` table, never from memory:
`AgentService.status_for(name)`, `open_task_count(name)`,
`agents_with_status()` (the whole roster).

## History

`AgentService.task_history(agent_name, status, limit)` reads through
the shared-memory service (`MemoryService.agent_task_history`, plan
§9) — the same `agent_tasks` rows the brain wrote in Phase 3 and the
memory API lists under `GET /api/memory/agent-tasks`.

## Cooperation — handoff / reassign

`AgentService.reassign(task_id, to_agent)` moves a task to another
agent:

- The SAME `agent_tasks` row moves: title, `payload` (capability +
  detail + everything the first agent produced) and `result` travel
  with it; only `agent_name` changes, and `status` becomes
  `reassigned` (still open work, now owed by the new agent). The
  payload gains `reassigned_from=<old agent>`, so the new agent can
  see who had it before.
- The move is audited (`agent.task_reassign`, "Task N reassigned from
  X to Y").
- The task is NOT re-run here. Re-execution of reassigned work is
  the Phase 7 task engine's job — Phase 6 hands the work over with
  its full context and stops there.

Reassigning to the same agent, to an unknown agent, or a task that
isn't the caller's → an error (see the API section).

## Brain planning integration

`core_brain/planning.py::plan_for(intent, message, agent=None)`:

- **Default routing** (unchanged from Phase 3, verified against the
  real roster): `research`/`question` → ORION, `web_search` → NOVA,
  `social_media` → PIXEL, `read_document` → ATLAS,
  `write_code`/`run_code` → NEXUS, `data_analysis` → QUANTUM,
  `scheduling` → CHRONOS, `general` → ORION.
- **Per-step routing (new in Phase 6):** a multi-step request
  classifies EACH step on its own words, so "research solar panels
  then write python code to compare prices then remind me tomorrow"
  leads with ORION, hands the coding step to NEXUS and the reminder
  to CHRONOS, with dependencies chaining step to step.
- **Any-agent override (new):** `agent="PIXEL"` runs every step under
  PIXEL; an unknown name raises `ValueError` (the brain surfaces it
  as `BrainError`).
- The routing map itself is read from `agents/roster.py`
  (`AGENT_FOR_INTENT`) — one source of truth, so the planner and the
  roster can never drift apart.

## UNIQUE / UNICA can perform every task directly

Verified, no new code needed: the Core Brain already does the work
itself (intent → plan → shared tools → provider answer) with the
answering persona's system prompt — agents are a coordination layer,
never a gate. Both personas' system prompts state "you can also
perform every task directly yourself", both list all seven agents as
`coordinated_agents`, and `tests/test_agents.py::test_personas_perform_every_task_directly`
proves a turn under EITHER persona answers without delegating. The
persona delegation interface (`persona.delegate(agent, title, …)`,
Phase 4) still validates agent names against the same roster.

## API

All endpoints need a bearer token. Roster/history reads work for any
authenticated user (history is scoped to the caller); creating and
reassigning tasks are **owner-only** (non-owner → `403`).

### `GET /api/agents`
The roster with live status and workload:
```json
[
  {
    "name": "NEXUS", "specialty": "Coding and Programming",
    "specialty_capability": "coding",
    "description": "NEXUS — Coding and Programming. ...",
    "capabilities": ["research", "web_search", "social_media",
      "files_documents", "coding", "data_analysis", "scheduling"],
    "status": "idle", "open_task_count": 0, "recent_tasks": []
  },
  { "...": "ORION ...", "...": "NOVA ...", "...": "PIXEL ...",
    "...": "ATLAS ...", "...": "QUANTUM ...", "...": "CHRONOS ..." }
]
```
No token → `401`.

### `GET /api/agents/{name}`
One agent, same shape, with `recent_tasks` (up to 10, newest first).
Name lookup is case-insensitive (`nexus`, `NEXUS`, `Nexus` all work).
Unknown agent → `404`.

### `GET /api/agents/{name}/tasks?status=&limit=`
That agent's task history, newest first. `status` filters
(`pending`/`running`/`done`/`failed`/`reassigned`); a bad status →
`400`. Unknown agent → `404`.

### `POST /api/agents/{name}/task` — owner-only
```json
{ "title": "write python code to sort a list",
  "detail": "standard library only",
  "capability": "coding", "persona": "unica" }
```
`capability` omitted → the agent's specialty; `persona` omitted →
`unica`. Runs the task through the brain and returns the finished
row (`200`, `status` `done` or `failed`, `result` the brain's answer
or the honest error, `capability` the recorded capability). Empty
title, unknown capability, unknown persona → `400`. Unknown agent →
`404`. Non-owner → `403`. No token → `401`.

### `POST /api/agents/tasks/{id}/reassign` — owner-only
```json
{ "to_agent": "ORION" }
```
→ `200` with the moved row (`agent_name` the new agent, `status`
`reassigned`, payload carrying `reassigned_from=<old>`). Unknown
task → `404` (a task that isn't the caller's is also `404` at the
service layer / `403` for a non-owner caller). Unknown agent, same
agent, or empty target → `400`. Non-owner → `403`. No token → `401`.

## What Phase 7 and Phase 8 still add (not built here)

- **Phase 7 — task distribution engine (plan §4):** the central
  engine — breaking complex work into subtasks, assigning by
  availability + workload, tracking progress and dependencies,
  reassigning FAILED tasks automatically, combining results into one
  final answer, and showing which agent does which task. Phase 6
  provides the pieces it will drive (roster, dispatch, run, status,
  history, manual reassign); the engine itself is not built yet.
  Reassigned tasks are left `pending`-for-the-new-agent as
  `reassigned` — Phase 7 picks them up and re-runs them.
- **Phase 8 — live browser workspaces (plan §5):** seven independent
  Playwright + Chromium workspaces, one per agent, with live activity,
  tabs, progress and logs. Nothing in this phase opens a browser:
  agent work here runs through the brain/tools, and no workspace is
  claimed to exist.

## Honest limits (UNTESTED)

- **Live Gemini agent work is UNTESTED** — this VM has no Gemini API
  key (never invent or request one). All execution tests run against
  the labelled mock provider; the code path (provider chain, retry +
  fallback, `BrainError` → `failed` row) is identical for a real
  provider, but a live Gemini run has not been observed.
- **Live browser workspaces are Phase 8**, not this phase.
- Agent "working" status is derived from open `agent_tasks` rows
  only — there is no background worker yet, so a task only runs while
  its API call (or service call) is executing. The Phase 7 engine
  adds queued/background execution.

---

# Master Plan 2 v3, Phase 5 — seven agents + Central Agent Controller (v3 §4/§5, supplement §1/§4/§5/§6)

Phase 5 does NOT rebuild the agents. The seven agents above, their
scopes, the equal-capabilities rule, the Core Brain, the task engine,
the live workspaces and the permission system are the **reused Plan 1
machinery** (branch `master-plan-1`, head `c1548b63` — `agents/`,
`core_brain/`, `task_engine/`, `browser/`, `security/permissions.py`
are byte-identical to that head in the Phase 5 branch). Phase 5 adds
the v3 §4/§5 layer around them: the Controller, lifecycle control,
the permission-checked tool surface, the versioned API, and the
dashboard drawers. Where v3 §4/§5 and Plan 1 disagree, v3 governs;
the agent design itself (same seven identities, same scope and
permission spirit) is unchanged.

## What is reused vs what is new

| Reused from Plan 1 (c1548b63, unchanged) | New in Phase 5 |
|---|---|
| `agents/roster.py` — identities, specialties, capabilities, default routing | `agents/control.py` — per-agent Start/Pause/Resume/Stop, persisted, owner-only, audited |
| `agents/service.py` — dispatch, run, status, history, reassign | `agents/tool_registry.py` — supplement §5 permission-checked tool surface over the one shared tool list |
| `core_brain/brain.py`, `planning.py`, `intent.py`, `tools.py`, `providers/` — understand, decompose, route, answer, retry + fallback | `controller/service.py` — Central Agent Controller: routing table, decompose, submit, verification, handoff trace, restart restore |
| `task_engine/engine.py` — distribution, workload assignment, bounded retry (1 reassignment), combined answer | `backend/main.py` — the `/api/v1/agents` + `/api/v1/controller/*` surface; emergency stop also halts all agents; startup restore |
| `browser/manager.py` — one persistent profile per agent, honest `login_required` / `challenge_detected` | `frontend/` — Agents + Controller drawers (v1 calls only) |
| `security/permissions.py` — the 6 named permissions; `security/lock.py` — Master Lock / emergency stop | `documentation/agents.md` — this section |

Two small adaptations to reused code (behaviour identical):
`core_brain/tools.py` gained a `default_tools()` factory so the brain
and the permission-checked registry share one tool list;
`agents/service.py` and `task_engine/engine.py` gained the lifecycle
check (paused/stopped agents take no work and are never picked).

## Agent scopes (v3 §4)

| Agent | Scope — may do | May NOT do |
|---|---|---|
| ORION | Deep research, source verification, facts, reports | Nothing is forbidden by scope — scope is a default specialty, not a restriction (equal-capabilities rule). What an agent may NOT do is decided by its **permissions** (below) and its **lifecycle state**, never by its name. |
| NOVA | Web search, sites, comparison | As ORION. |
| PIXEL | Social content, posts, videos, accounts (publishing only with the owner's confirmation) | As ORION. |
| ATLAS | Files, folders, organisation | As ORION. |
| NEXUS | Programming, analysis, debugging, development | As ORION. |
| QUANTUM | Data, calculation, charts, reports | As ORION. |
| CHRONOS | Alarms, reminders, calendar, schedules (schedules/reminds via the task system; actual alarm sounding is Phase 7) | As ORION. |

## Permissions (the 6 named, Plan 1 Phase 13 — preserved, amendments §C V3-9)

`browse`, `send_publish`, `files`, `integrations`, `voice`, `tasks`.
Every agent holds all six by default; the owner may revoke any per
agent (Security panel / `POST /api/security/agents/{agent}/permissions`).
Capabilities map to permissions (`research`/`web_search` → `browse`,
`social_media` → `send_publish`, `files_documents` → `files`,
`coding`/`data_analysis`/`scheduling` → `tasks`). **Agents can never
change their own permissions** — there is no code path from an agent
context to the permission endpoints (agent contexts get 403 there),
and the same holds for lifecycle state.

## Lifecycle control (supplement §4)

`running` (default) → `paused` → `running` (`resume`/`start`);
`running`/`paused` → `stopped` (`stop`, needs `confirm=true`);
`stopped`/`paused` → `running` (`start`). Invalid transitions are
409 and change nothing. State lives in `preferences`
(`agents.<NAME>.state`), so it survives restart — a restart never
silently restarts a stopped agent. A paused/stopped agent refuses
new work (409) and is never picked by the Controller's load
balancing; the Controller routes the same work to a running agent
instead. The Global Emergency Stop
(`POST /api/security/emergency-stop`) now also stops all seven agents
(persisted, audited `agent.stopped`); after unlock they stay stopped
until the owner starts them again.

## Central Agent Controller (v3 §5)

`controller/service.py::AgentController` over the reused task engine:

- **Routing table** — every intent/capability → specialist agent →
  the permission that step needs, read from the roster (one source of
  truth). Exposed at `GET /api/v1/controller/routing`.
- **Decompose** — `POST /api/v1/controller/decompose` understands a
  request (Core Brain intent) and splits it into steps with the right
  agent and dependencies, WITHOUT running it. This is the supplement
  §1 entry point; the same plan runs on submit.
- **Submit** — `POST /api/v1/controller/tasks` (201): decompose,
  distribute by live workload, run, verify, return one unified
  answer to the calling persona. Routing decides the agents — there
  is no explicit-agent override on the Controller (run one agent
  directly via `POST /api/agents/{name}/task`).
- **Bounded retry** — `retry_limit = 1`: a failed subtask is retried
  exactly once, with a DIFFERENT agent (never back to the one that
  failed); after that it fails honestly, naming both agents and both
  errors. Max 2 attempts per subtask, stated in every task response.
- **Progress** — `done / total / percent` plus per-subtask status and
  attempts, persisted on `distributed_tasks` / `agent_tasks`, visible
  at `GET /api/v1/controller/tasks[/…]`.
- **Verification before delivery** — `verification.verified` is true
  only when every subtask has a real result, no subtask exceeded the
  retry limit, the combined answer contains every finished subtask,
  no subtask failed, and the parent status matches the subtasks.
- **One agent's failure never stops the system** — the failed step
  is reassigned, a failed dependency is skipped honestly, the parent
  finishes `partially_failed` with the finished parts still
  delivered.
- **Handoff trace** — every move between agents (manual reassign and
  automatic retry-reassign) is in the audit log and readable at
  `GET /api/v1/controller/handoffs` (filterable by task id), with
  from → to agents and the reason.
- **Cooperation history, work history, error reports** — persisted
  as `agent_tasks` rows + audit events (`agent.task_*`,
  `task_engine.subtask_*`, `controller.restore`, `tool.*`); read them
  through the task/agent history endpoints and `GET /api/security/audit`.

## Tool Registry (supplement §5)

`agents/tool_registry.py` — the same two shared tools the brain uses
(`read_document` → permission `files`, timeout 30 s;
`run_code` → permission `tasks`, timeout 35 s, owner-only on top),
each registered with purpose, input/output schema, permission,
timeout and a named test case. Calls are permission-checked (403 +
`tool.denied` audit when revoked), wall-clock timed out (504), and
logged (`tool.call` / `tool.failed` / `tool.timeout`). API:
`GET /api/v1/controller/tools`,
`POST /api/v1/controller/tools/{tool}/call` (400 unknown agent,
403 revoked permission / non-owner code run, 404 unknown tool,
502 tool failure, 504 timeout).

## Restart restore (supplement §4)

`controller.restore_interrupted_tasks` runs at app startup for every
user AND on demand at `POST /api/v1/controller/restore`: `running`
rows → `failed` with "Interrupted by restart — the task did not
finish" (a `running` row after a restart means the process died
mid-run, since execution is synchronous); `running` parents are
recomputed from their subtasks (combined answer rebuilt from the
finished parts); `pending`/`reassigned` rows are left open for
resumption — never silently re-run, never fabricated. Idempotent.

## API (v3 §4/§5, all versioned)

Reads need any authenticated user (scoped to the caller); mutations
are owner-only, 423 while the Master Lock is on, and refuse agent
contexts on the control surfaces.

| Endpoint | Notes |
|---|---|
| `GET /api/v1/agents` | Roster + `control_state`, `status` (`paused`/`stopped` while halted, else `idle`/`working`), `workspace` (status, profile dir, current URL/task), `permissions`, `open_task_count`. |
| `GET /api/v1/agents/{name}` | One agent in full, with `recent_tasks` (10). Unknown agent → 404. |
| `POST /api/v1/agents/{name}/start\|pause\|resume\|stop` | Lifecycle; stop needs `{"confirm": true}`. Invalid transition → 409. Agent context → 403. |
| `GET /api/v1/controller/routing` | Routing table + `retry_limit` (1) + `max_attempts_per_subtask` (2). |
| `POST /api/v1/controller/decompose` | `{request}` → `{intent, steps: [{index, title, agent, depends_on, tool}]}`. No execution. Empty → 400. |
| `POST /api/v1/controller/tasks` (201) | `{request, persona?}` → task with `plan`, `progress`, `verification`, `handoffs`, `retry_limit`. Empty/bad persona → 400; no agent available → 409. |
| `GET /api/v1/controller/tasks[?limit=]` | Newest first, with progress + verification. |
| `GET /api/v1/controller/tasks/{id}` | One task in full. Unknown → 404. |
| `GET /api/v1/controller/handoffs[?task_id=&limit=]` | Handoff trace, newest first. |
| `GET /api/v1/controller/tools` | Registry with full §5 metadata. |
| `POST /api/v1/controller/tools/{tool}/call` | `{agent?, args}` → `{tool, agent, result}`. See Tool Registry above. |
| `POST /api/v1/controller/restore` | `{interrupted_tasks_failed, parents_recomputed, open_tasks_left}`. |

## Dashboard

Top-bar **Agents** button → drawer: the seven agents with lifecycle
state, live workspace status + profile directory, open tasks,
permissions, and Start/Pause/Resume/Stop controls (stop confirms
first). Top-bar **Controller** button → drawer: a submit box for
multi-step work, the routing table with the stated retry limit,
recent tasks with progress + verification, and the handoff trace.
Both drawers call only `/api/v1/*`.

## Honest limits (Phase 5 — NOT built, NOT hidden)

- **Live browser workspaces per agent are Phase 6's full build —
  BUILT in Phase 6 (v3 §6).** See the Phase 6 section below; the
  bullet that follows in the original Phase 5 text is kept for the
  record of what Phase 5 itself did not claim.
  Phase 5 reuses the Plan 1 workspace pattern (one persistent profile
  per agent, `~/.unique-ai/workspaces/<AGENT>`) and proves separation
  (T-5: distinct profile dirs, cross-agent use refused 403) — it does
  not rebuild the Playwright layer and no live browser run is claimed
  in this phase.
- **Voice chain, wake word, alarms firing, studios, map,
  integrations are later phases.** CHRONOS schedules/reminds via the
  task system; actual alarm sounding is Phase 7.
- **Per-person encrypted API-key store is still not wired up**
  (Phase 9 decision — see `documentation/cloud-base.md` §9). Keys
  remain environment-only.
- **Live Gemini agent work is UNTESTED** (no key in this VM) — all
  execution tests run against the labelled mock provider.
- **No background worker yet** — a task only runs while its API call
  is executing; progress is queryable afterwards because every row is
  persisted.
- **Service-worker cache version stays `unique-ai-shell-v1`**
  (pinned by `tests/test_phase3_web_pwa.py`, which asserts the
  literal string). Phase 5's `app.js` change therefore does not
  invalidate old cached app shells; bumping it needs that test's
  literal updated in a later phase.

## Master Plan 2 v3, Phase 6 — per-agent live browser workspaces (v3 §6)

Phase 6 closes the gap Phase 5 named: the seven agents' live
browser workspaces are now FULLY built on the v3 §6 surface — read
pages, fill forms (submit only with the owner's explicit
confirmation), download and upload files, multi-step web workflows,
and sharing results between agents — all through each agent's own
persistent Chromium profile. It reuses the Plan 1 workspace
machinery (`browser/manager.py`: navigate/search/screenshot/close,
per-agent profiles, honest states) and extends it with small
clearly-marked Phase 6 additions; nothing is rebuilt as a separate
standalone thing.

The other half of the gap was wiring: the task engine ran subtasks
through the brain only, and the Controller built its own engine with
no workspace manager, so live workspace results never reached a
Controller task. Phase 6 threads the app's workspace manager through
`TaskEngine` → its `AgentService` and `AgentController` → its
`TaskEngine` (optional parameter throughout; without one, behaviour
is exactly Phase 5), and the v1 controller routes pass
`app.state.workspace_manager`. After a successful brain run, a
`web_search` / `research` subtask appends the real live workspace
search results via the reused
`AgentService._append_live_web_results` — a Controller task's
combined answer now carries real result titles/URLs, and a workspace
failure is recorded honestly instead of faking the `done` state.

The versioned surface is `/api/v1/workspaces` + `/api/v1/agents/
{agent}/workspace/*` (list, status, navigate, search, read, fill,
download, multipart upload, attach, workflow, share, screenshot,
close, close-all), mirroring the old `/api/workspaces/*` patterns
exactly; the old routes are untouched. The workspace drawer calls
only the v1 surface, with Read page + Download + Upload + Workflow +
Share controls. Full detail: `documentation/workspaces.md`
(Phase 6 section). Tests: `tests/test_phase6_agent_browsers.py`
(23 tests: v1 surface, auth matrix, live browser checks, local-server
fill/download/upload/attach, workflows, share, Controller web
results, close-all) — T-5 (live-browser-workspace portion), T-6
(share = cooperation evidence) and T-7 (controller web results)
coverage.
