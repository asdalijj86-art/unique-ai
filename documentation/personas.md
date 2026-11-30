# UNIQUE + UNICA Personas (Master Plan 1, Phase 4, plan §2; Master Plan 2, Phase 4, v3 §3)

Two equally intelligent AI personalities. Both are friendly, loving,
natural and helpful, both understand Urdu, English and Roman Urdu, both
share the same memory and conversation context, and both can coordinate
all seven agents (ORION, NOVA, PIXEL, ATLAS, NEXUS, QUANTUM, CHRONOS —
Phase 6).

| Persona | Gender | Role | Voice (Phase 11) |
|---|---|---|---|
| **UNICA** | female | **First-run default** — answers before the user picks a persona | Edge TTS `ur-PK-UzmaNeural`, fallback Gemini TTS `Sulafat` |
| **UNIQUE** | male | Switchable by name | Edge TTS `ur-PK-AsadNeural`, fallback Gemini TTS `Salman` |

## Master Plan 2 — Phase 4: the v3 §3 rule (v3 §3 governs)

> «ڈیفالٹ اسسٹنٹ صارف کی آخری منتخب ترجیح ہوگا۔ دوسرے کو نام لے کر
> بلایا جا سکے گا۔ دونوں بنیادی صلاحیتوں میں برابر ہوں گے۔»

- **The default is the user's last preference.** It is the persisted
  `active_persona` preference — whichever persona was picked most
  recently answers. There is no permanent default.
- **First run with no preference: UNICA answers.** That is the
  first-run default only. The old rule "UNICA is always the default"
  does NOT survive — see amendments §E decision D-3, which records
  that v3 §3 replaces it. In code, `DEFAULT_PERSONA` /
  `default_persona()` / `is_default` all mean *first-run* default;
  `is_active` on the API is the *current* default.
- **The other assistant is summoned by name** — see
  "Name-invocation routing" below.
- **Both are equal in basic capability** and share memory and
  conversation context.
- **Standard spellings are UNIQUE and UNICA only** (amendments D-4).
  The old spelling "Uniqa" is rejected everywhere (`persona:
  "uniqa"` → 400; "Uniqa, …" does not route).

## API — versioned surface (`/api/v1`, Phase 4)

Same shapes as the Plan 1 `/api/personas` endpoints, and the same
single source of truth: the v1 switch writes the same
`active_persona` preference row, so the old endpoints and v1 can
never disagree about which persona is active. All three need a
bearer token; the switch is owner-only and refuses with **423**
while the Master Lock is on.

### `GET /api/v1/personas`
Both personas, each with its voice config, `is_active` (the current
default) and `is_default` (the first-run default marker, UNICA).

### `GET /api/v1/personas/current`
The active persona — i.e. the current default — same shape as one
entry above.

### `POST /api/v1/personas/switch`
```json
{ "persona": "unique" }
```
→ `200` with `{"active_persona": "unique", "display_name": "UNIQUE",
"previous_persona": "unica"}`. Unknown name → `400`. Non-owner →
`403`. Master Lock on → `423`. No token → `401`.

The `active_persona` preference also syncs across devices through
the Phase 2 sync layer (`preference` is an appliable sync entity),
so the default follows the account, not one device.

## Name-invocation routing

A chat message that names the other assistant reaches it
(`personalities/invocation.py`, `detect_name_invocation`). The rule,
pinned by `tests/test_phase4_unique_unica.py`:

| Message form | Example | Result |
|---|---|---|
| **Switch request** — an explicit switch/talk/call verb + name, or the bare name | `switch to UNIQUE`, `talk to UNICA`, `call UNIQUE`, `Can you switch to UNICA?`, `UNIQUE`, `یونیکا کو بلاؤ`, `مجھے یونیک سے بات کرنی ہے`, `یونیکا` | Named persona answers **and** becomes the new stored default |
| **Address** — the message STARTS with a persona name | `UNIQUE, tell me a story`, `UNICA: what is …?`, `Hey UNIQUE, hello`, `یونیکا، سلام` | Named persona answers **this turn only**; stored default unchanged |
| **Mention** — the name appears anywhere else | `Tell UNICA I said hello` | Active persona answers; nothing changes |

Accepted names: Latin `UNIQUE` / `UNICA` (any case) and Urdu-script
`یونیک` / `یونیکا`. An explicit `persona` field on
`POST /api/brain/chat` still wins over any naming in the message.
A message whose first word is a persona name is read as addressed
to that persona even when the rest is an ordinary sentence — that is
the documented cost of a first-word rule; it never changes the
stored default, and both personas are equally capable, so no work
is ever lost to it. Voice turns (`/ws/voice`) route switch requests
by name since Phase 7 ("یونیکا کو بلاؤ" / "switch to UNIQUE" / the
bare name — see `voice/commands.py`); a leading address in a voice
turn ("UNICA, what time is it?") is still answered by the active
persona — that half of the rule is text-chat only.

## Dashboard switcher (Phase 3 dashboard, Phase 4 wiring)

- The avatar cards and the persona list call `GET /api/v1/personas`
  and `POST /api/v1/personas/switch` (no longer the unversioned
  endpoints).
- The **Assistants** drawer (top-bar button) lists both personas
  with their configured voice IDs (Edge + Gemini fallback), marks
  the current default, and offers a switch button per persona.
- Switching keeps the open conversation: the other persona
  continues the same conversation and the same task — it never
  starts a new chat or loses history (T-4 behaviour in the UI).
- Honest note in the drawer: live voice switching (Edge → Gemini →
  Piper chain, wake word, speech-to-text) arrives in Phase 7 —
  switching now changes which assistant answers text chat. The
  voice IDs shown are the configured voices, not a claim of live
  audio.

The female persona is named **UNICA** (plan §2) — not Uniqa. The old
name is gone from the new build; `persona: "uniqa"` is rejected.

## Where the code lives

- `personalities/definitions.py` — both persona definitions (identity,
  system prompt, languages, voice config, memory scope), the agent
  roster the delegation interface validates against, and the
  `delegate_to_agent()` / `PersonaDefinition.delegate()` delegation
  records.
- `personalities/service.py` — which persona is active for a user,
  persisted in the `preferences` table (`active_persona` key). The
  persisted preference IS the default (MP2 v3 §3); UNICA is the
  first-run default only.
- `personalities/invocation.py` — name-invocation routing (MP2
  Phase 4): switch requests vs leading addresses vs mentions, Latin
  and Urdu-script names.
- `personalities/__init__.py` — public exports.
- `core_brain/brain.py` — the Core Brain sends the answering persona's
  system prompt to the LLM on every turn (`BrainResult.persona` records
  which persona answered).
- `backend/main.py` — the persona API (below) and the brain-chat wiring.

## Switching — lossless by design

Switching changes exactly ONE row: the user's `active_persona`
preference. Conversations, messages and agent tasks are never touched,
so nothing is ever lost across a switch. This is proven by
`tests/test_personas_api.py::test_switch_is_lossless` (a UNICA
conversation with its messages and agent-task rows survives a switch to
UNIQUE and back, and stays usable afterwards).

Only the **owner** may switch (non-owner → 403). Every switch is written
to the audit log (`persona_switch` event).

## API

All endpoints need a bearer token (owner login). The switch endpoint
additionally needs the owner account.

### `GET /api/personas`
Both personas, each with its voice config and `is_active` flag.

```json
[
  {
    "name": "unica",
    "display_name": "UNICA",
    "gender": "female",
    "description": "...",
    "languages": ["Urdu", "English", "Roman Urdu"],
    "is_default": true,
    "is_active": true,
    "shared_memory": true,
    "coordinated_agents": ["ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS"],
    "voice": {
      "gender": "female",
      "provider": "edge-tts",
      "voice_id": "ur-PK-UzmaNeural",
      "language": "ur-PK",
      "fallback_provider": "gemini-tts",
      "fallback_voice_id": "Sulafat",
      "rate": 1.0, "pitch": 1.0, "volume": 1.0,
      "status": "wired",
      "implemented_in_phase": 11
    }
  },
  { "...": "UNIQUE, male, is_active false ..." }
]
```

### `GET /api/personas/current`
The active persona, same shape as one entry above.

### `POST /api/personas/switch`
```json
{ "persona": "unique" }
```
→ `200` with `{"active_persona": "unique", "display_name": "UNIQUE",
"previous_persona": "unica"}`. Unknown name → `400`. Non-owner → `403`.
No token → `401`.

### `POST /api/brain/chat` and personas
- `persona` omitted → the user's **active** persona answers — the
  last preference (first-run default UNICA until switched). The
  response `persona` field names the persona that answered, and a new
  conversation row records it (`conversation.persona`).
- `persona` given (`"unique"` / `"unica"`) → that persona answers for
  this turn only; the active persona is unchanged. An explicit
  `persona` field also wins over any name in the message text.
- A message that names a persona is routed by the name-invocation
  rule above (switch request persists the new default; leading
  address answers one turn only; mid-sentence mention changes
  nothing).
- Unknown `persona` → `400` (unchanged from Phase 3).

## Voice config — honest status

The voice records in `personalities/definitions.py` are the
configuration the Phase 11 voice pipeline wires up: provider + voice
ID, fallback provider + voice ID, rate/pitch/volume defaults. Every
record carries `"status": "wired"` and `"implemented_in_phase": 11`.

Phase 11 built the real voice system (streaming STT/TTS, Urdu
pronunciation, VAD, interruptible speech, reconnection, fallback
providers) around these exact records — see
`documentation/voice.md`. Hearing a persona speak live is still
**UNTESTED** in this VM — it has no microphone or speakers — but the
full loop is proven end-to-end with pre-recorded audio
(`scripts/verify_voice.py`); live mic + playback can only be tested
on the user's laptop.

## Agent coordination interface

`persona.delegate(agent_name, title, detail="")` (or
`delegate_to_agent(persona, agent_name, title, ...)`) returns a
`Delegation` record: `{persona, agent_name, title, detail,
status="pending"}`. It validates the persona and the agent name against
the seven plan agents (unknown agent → `ValueError`). The record is the
interface — the agents themselves are Phase 6 and the task distribution
engine is Phase 7; until then no delegation is executed.

## Memory scoping

- **Shared:** conversation context and long-term memory. Either persona
  can continue a conversation the other started; `memory_scope(name)`
  in `personalities/definitions.py` describes the scope.
- **Per-persona:** notes stored in the Phase 2 `memories` table under
  the persona's own name (`persona` column). Full memory services
  (search/edit/export/backup) are Phase 5.

## What Phase 11 added (built after this phase)

Streaming speech recognition and generation, voice activity detection,
interruption handling, reconnect logic, fallback voice providers and
continuous conversation — see `documentation/voice.md`. 24/7 operation
still needs a powered computer/server, internet and available
providers (plan §2).

## Phase 4 honest limits (what this phase does NOT claim)

- **No live audio sample.** The voice IDs are configuration records
  (Edge TTS `ur-PK-AsadNeural` / `ur-PK-UzmaNeural`, Gemini fallback
  `Salman` / `Sulafat`). Edge TTS returns 403 in this VM, so no
  audio sample per assistant is claimed here — T-3's "one audio
  sample per assistant" evidence needs a live run (Phase 7/11).
- **Voice chain was Phase 7 (built since).** At Phase 4 time, wake
  word, STT, the Edge→Gemini→Piper chain, voice commands, alarms and
  live voice switching were not built; Phase 7 built them (see
  `documentation/voice.md`). Live mic accuracy and live alarm ringing
  on a real laptop still need his laptop.
- **No two-device run.** The `active_persona` preference syncs via
  the Phase 2 sync layer (tested as a push), but the full
  two-device flow (two real devices, offline edits on both) is not
  run here — T-2/T-8's cross-device evidence needs two devices.
- **Name-invocation: text-chat + voice switch requests (since Phase
  7).** Text chat routes by name (`POST /api/brain/chat`); the voice
  WebSocket routes switch requests by name ("یونیکا کو بلاؤ" /
  "switch to UNIQUE" / the bare name). A leading address in a voice
  turn is still answered by the active persona.
- **Per-persona notes stay scoped.** Shared memories (the default)
  are identical for both personas; a note filed under one persona's
  own name is visible to that persona only — pinned by test, by
  design, not a silo bug.
