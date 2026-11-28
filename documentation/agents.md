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
