# UNIQUE + UNICA Personas (Master Plan 1, Phase 4, plan §2)

Two equally intelligent AI personalities. Both are friendly, loving,
natural and helpful, both understand Urdu, English and Roman Urdu, both
share the same memory and conversation context, and both can coordinate
all seven agents (ORION, NOVA, PIXEL, ATLAS, NEXUS, QUANTUM, CHRONOS —
Phase 6).

| Persona | Gender | Role | Voice (Phase 11) |
|---|---|---|---|
| **UNICA** | female | **Default** — answers unless UNIQUE is active or requested | Edge TTS `ur-PK-UzmaNeural`, fallback Gemini TTS `Sulafat` |
| **UNIQUE** | male | Switchable by name | Edge TTS `ur-PK-AsadNeural`, fallback Gemini TTS `Salman` |

The female persona is named **UNICA** (plan §2) — not Uniqa. The old
name is gone from the new build; `persona: "uniqa"` is rejected.

## Where the code lives

- `personalities/definitions.py` — both persona definitions (identity,
  system prompt, languages, voice config, memory scope), the agent
  roster the delegation interface validates against, and the
  `delegate_to_agent()` / `PersonaDefinition.delegate()` delegation
  records.
- `personalities/service.py` — which persona is active for a user,
  persisted in the `preferences` table (`active_persona` key).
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
      "status": "defined-not-wired",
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
- `persona` omitted → the user's **active** persona answers (UNICA
  until switched). The response `persona` field names the persona that
  answered, and a new conversation row records it (`conversation.persona`).
- `persona` given (`"unique"` / `"unica"`) → that persona answers for
  this turn only; the active persona is unchanged.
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
