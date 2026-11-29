"""Master Plan 2 v3 — Phase 4 (UNIQUE + UNICA) tests (T-3, T-4, T-8 persona portion).

Covers, on the versioned ``/api/v1`` persona surface:
- T-3: both personas available via v1, distinct voice IDs in config
  (Edge TTS + Gemini fallback — CONFIG records only; no audio sample
  is claimed here, Edge TTS returns 403 in this VM), first-run
  default UNICA, default = last preference persisting across
  sessions, old endpoints and v1 agreeing on the active persona.
- T-4: switching mid-task preserves full conversation history and
  task state — no message dropped or duplicated — and the other
  persona continues the SAME conversation.
- T-8 (persona portion): both personas read/write the SAME shared
  memory and conversation history (no per-persona silo). Per-persona
  notes stay scoped to their persona — that boundary is pinned too.
- Name-invocation routing (v3 §3): a switch request persists the new
  default; a leading address answers for this turn only; a
  mid-sentence mention changes nothing.
- Master Lock blocks the v1 switch with 423; the ``active_persona``
  preference syncs across devices through the Phase 2 sync layer.
- The dashboard switcher calls the v1 endpoints and carries the
  honest Phase 7 note (live voice switching is not claimed).

Only this file is new: ``git diff -- tests/`` shows nothing else.
"""

from __future__ import annotations

import os

from database.models import AgentTask, Conversation, ConversationMessage
from personalities import detect_name_invocation


def _register_and_login(client, username="owner", password="Password123"):
    registered = client.post(
        "/api/auth/register", json={"username": username, "password": password}
    )
    assert registered.status_code in (200, 201), registered.text
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _login(client, username="owner", password="Password123"):
    """A fresh login for an already-registered user (a new session)."""
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


def _second_user_headers(client):
    return _register_and_login(client, "guest", "Password123")


def _chat(client, headers, message, **extra):
    response = client.post(
        "/api/brain/chat", json={"message": message, **extra}, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _v1_current(client, headers):
    response = client.get("/api/v1/personas/current", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["name"]


def _lock(client, headers):
    assert (
        client.post("/api/security/emergency-stop", json={"confirm": True}, headers=headers).status_code
        == 200
    )


def _unlock(client, headers):
    assert (
        client.post("/api/security/unlock", json={"confirm": True}, headers=headers).status_code
        == 200
    )


# ---------------------------------------------------------------------------
# T-3 — both assistants available (v1 surface)
# ---------------------------------------------------------------------------


def test_v1_personas_lists_both_with_distinct_voice_ids(client):
    headers = _owner_headers(client)
    response = client.get("/api/v1/personas", headers=headers)
    assert response.status_code == 200, response.text
    personas = response.json()
    assert [p["name"] for p in personas] == ["unica", "unique"]
    by_name = {p["name"]: p for p in personas}

    unica = by_name["unica"]
    assert unica["display_name"] == "UNICA"
    assert unica["gender"] == "female"
    assert unica["is_active"] is True
    # is_default marks the FIRST-RUN default (UNICA), not a permanent
    # default — the current default is whichever persona is_active.
    assert unica["is_default"] is True
    assert unica["shared_memory"] is True
    assert unica["coordinated_agents"] == [
        "ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS",
    ]
    # Distinct voice IDs in CONFIG (no audio sample claimed — Edge TTS
    # returns 403 in this VM, so no live audio is asserted anywhere).
    assert unica["voice"]["voice_id"] == "ur-PK-UzmaNeural"
    assert unica["voice"]["provider"] == "edge-tts"
    assert unica["voice"]["fallback_provider"] == "gemini-tts"
    assert unica["voice"]["fallback_voice_id"] == "Sulafat"

    unique = by_name["unique"]
    assert unique["display_name"] == "UNIQUE"
    assert unique["gender"] == "male"
    assert unique["is_active"] is False
    assert unique["is_default"] is False
    assert unique["voice"]["voice_id"] == "ur-PK-AsadNeural"
    assert unique["voice"]["fallback_voice_id"] == "Salman"
    assert unique["voice"]["voice_id"] != unica["voice"]["voice_id"]
    assert unique["voice"]["fallback_voice_id"] != unica["voice"]["fallback_voice_id"]


def test_v1_current_first_run_default_is_unica(client):
    headers = _owner_headers(client)
    current = client.get("/api/v1/personas/current", headers=headers)
    assert current.status_code == 200, current.text
    assert current.json()["name"] == "unica"
    assert current.json()["is_active"] is True


def test_v1_personas_requires_auth(client):
    assert client.get("/api/v1/personas").status_code == 401
    assert client.get("/api/v1/personas/current").status_code == 401
    assert client.post("/api/v1/personas/switch", json={"persona": "unique"}).status_code == 401


def test_v1_switch_persists_and_old_and_v1_agree(client):
    headers = _owner_headers(client)
    switched = client.post(
        "/api/v1/personas/switch", json={"persona": "unique"}, headers=headers
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["active_persona"] == "unique"
    assert switched.json()["display_name"] == "UNIQUE"
    assert switched.json()["previous_persona"] == "unica"

    # Both surfaces agree, immediately and after re-reads.
    assert _v1_current(client, headers) == "unique"
    assert client.get("/api/personas/current", headers=headers).json()["name"] == "unique"
    listed_v1 = {p["name"]: p for p in client.get("/api/v1/personas", headers=headers).json()}
    listed_old = {p["name"]: p for p in client.get("/api/personas", headers=headers).json()}
    assert listed_v1["unique"]["is_active"] is True
    assert listed_v1["unica"]["is_active"] is False
    assert listed_old["unique"]["is_active"] is True
    assert listed_old["unica"]["is_active"] is False

    # Switching back through the OLD endpoint is visible on v1 too —
    # one preference row, one source of truth, either direction.
    back = client.post(
        "/api/personas/switch", json={"persona": "UNICA"}, headers=headers
    )
    assert back.status_code == 200, back.text
    assert _v1_current(client, headers) == "unica"


def test_v1_switch_default_persists_across_sessions(client):
    headers = _owner_headers(client)
    assert (
        client.post("/api/v1/personas/switch", json={"persona": "unique"}, headers=headers).status_code
        == 200
    )
    # A fresh login (a new session) still sees the last preference.
    fresh_headers = _login(client, "owner")
    assert _v1_current(client, fresh_headers) == "unique"
    # And chat in the new session is answered by the last preference.
    assert _chat(client, fresh_headers, "hello")["persona"] == "unique"


def test_v1_switch_unknown_persona_is_400(client):
    headers = _owner_headers(client)
    response = client.post(
        "/api/v1/personas/switch", json={"persona": "someone-else"}, headers=headers
    )
    assert response.status_code == 400, response.text
    assert _v1_current(client, headers) == "unica"
    # The old spelling is not a persona either (v3 §3 / D-4).
    assert (
        client.post("/api/v1/personas/switch", json={"persona": "uniqa"}, headers=headers).status_code
        == 400
    )
    assert _v1_current(client, headers) == "unica"


def test_v1_switch_forbidden_for_non_owner(client):
    headers = _owner_headers(client)
    guest = _second_user_headers(client)
    response = client.post(
        "/api/v1/personas/switch", json={"persona": "unique"}, headers=guest
    )
    assert response.status_code == 403, response.text
    assert _v1_current(client, headers) == "unica"


def test_v1_switch_blocked_by_master_lock_423(client):
    headers = _owner_headers(client)
    _lock(client, headers)
    locked = client.post(
        "/api/v1/personas/switch", json={"persona": "unique"}, headers=headers
    )
    assert locked.status_code == 423, locked.text
    # Reads still work while locked; the default did not move.
    assert client.get("/api/v1/personas/current", headers=headers).status_code == 200
    assert _v1_current(client, headers) == "unica"
    _unlock(client, headers)
    assert (
        client.post("/api/v1/personas/switch", json={"persona": "unique"}, headers=headers).status_code
        == 200
    )
    assert _v1_current(client, headers) == "unique"


def test_active_persona_syncs_via_phase2_push(client):
    """The default follows the account, not one device: the Phase 2
    sync layer applies ``preference`` entities, and ``active_persona``
    is a preference row — pushing it changes the v1 current persona."""
    headers = _owner_headers(client)
    pushed = client.post(
        "/api/v1/sync/push",
        json={
            "entity_type": "preference",
            "entity_id": "active_persona",
            "operation": "update",
            "payload": {"key": "active_persona", "value": "unique"},
        },
        headers=headers,
    )
    assert pushed.status_code == 201, pushed.text
    assert _v1_current(client, headers) == "unique"
    assert _chat(client, headers, "hello")["persona"] == "unique"


# ---------------------------------------------------------------------------
# T-4 — switching preserves conversation + task state
# ---------------------------------------------------------------------------


def test_switch_preserves_history_and_task_state(client, db_session):
    headers = _owner_headers(client)

    # 1. Multi-turn task as UNICA (first-run default): 3 plan steps.
    first = _chat(
        client,
        headers,
        "research solar panels then compare prices then write a summary",
    )
    assert first["persona"] == "unica"
    conversation_id = first["conversation_id"]
    assert len(first["subtasks"]) == 3

    # 2. Switch to UNIQUE via v1, then continue the SAME conversation.
    assert (
        client.post("/api/v1/personas/switch", json={"persona": "unique"}, headers=headers).status_code
        == 200
    )
    second = _chat(
        client, headers, "continue the summary", conversation_id=conversation_id
    )
    assert second["persona"] == "unique"
    assert second["conversation_id"] == conversation_id
    # UNIQUE saw UNICA's turns: prior-turn context was passed in.
    assert second["recent_turns"] >= 1

    # 3. Switch back to UNICA and continue again — still one conversation.
    assert (
        client.post("/api/v1/personas/switch", json={"persona": "unica"}, headers=headers).status_code
        == 200
    )
    third = _chat(client, headers, "and now?", conversation_id=conversation_id)
    assert third["persona"] == "unica"
    assert third["conversation_id"] == conversation_id

    # 4. Full history present, in order, nothing dropped or duplicated.
    messages = (
        db_session.query(ConversationMessage)
        .filter_by(conversation_id=conversation_id)
        .order_by(ConversationMessage.id)
        .all()
    )
    assert [m.role for m in messages] == [
        "user", "assistant", "user", "assistant", "user", "assistant",
    ]
    assert messages[0].content.startswith("research solar panels")
    assert messages[2].content == "continue the summary"
    assert messages[4].content == "and now?"
    assert len({m.id for m in messages}) == 6

    # 5. Task state present: 3 steps from the UNICA turn + 1 per
    # continuation turn, all done, none duplicated or lost.
    tasks = db_session.query(AgentTask).filter_by(user_id=1).all()
    assert len(tasks) == 5
    assert all(t.status == "done" for t in tasks)

    # 6. The conversation row itself survives the switches untouched.
    conversation = db_session.query(Conversation).filter_by(id=conversation_id).one()
    assert conversation.persona == "unica"  # creation persona, kept
    assert conversation.user_id == 1


# ---------------------------------------------------------------------------
# T-8 (persona portion) — shared memory, no per-persona silo
# ---------------------------------------------------------------------------

_TOKEN = "zirconium orchid 9271"


def _write_memory(client, headers, content, persona="shared", kind="fact"):
    response = client.post(
        "/api/memory",
        json={"content": content, "kind": kind, "persona": persona},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_shared_memory_read_by_both_personas(client):
    headers = _owner_headers(client)
    memory = _write_memory(
        client, headers, f"My favourite flower is the {_TOKEN}."
    )
    assert memory["persona"] == "shared"

    # UNICA (active) recalls it.
    as_unica = _chat(client, headers, f"what flower do I like? {_TOKEN}")
    assert as_unica["persona"] == "unica"
    assert {m["id"] for m in as_unica["recalled_memories"]} == {memory["id"]}

    # Switch to UNIQUE — the same memory is recalled, identical content.
    assert (
        client.post("/api/v1/personas/switch", json={"persona": "unique"}, headers=headers).status_code
        == 200
    )
    as_unique = _chat(client, headers, f"what flower do I like? {_TOKEN}")
    assert as_unique["persona"] == "unique"
    recalled = {m["id"]: m for m in as_unique["recalled_memories"]}
    assert memory["id"] in recalled
    assert recalled[memory["id"]]["content"] == memory["content"]
    assert recalled[memory["id"]]["persona"] == "shared"


def test_per_persona_note_is_scoped_not_shared(client):
    """The boundary of the shared store: a note filed under one
    persona is visible to that persona only. Shared notes (the
    default) are visible to both — see the test above."""
    headers = _owner_headers(client)
    memory = _write_memory(
        client, headers, f"UNICA-only note about the {_TOKEN}.", persona="unica"
    )
    # UNIQUE (switched) does not recall UNICA's note.
    assert (
        client.post("/api/v1/personas/switch", json={"persona": "unique"}, headers=headers).status_code
        == 200
    )
    as_unique = _chat(client, headers, f"what is the {_TOKEN} note?")
    assert memory["id"] not in {m["id"] for m in as_unique["recalled_memories"]}
    # UNICA does.
    assert (
        client.post("/api/v1/personas/switch", json={"persona": "unica"}, headers=headers).status_code
        == 200
    )
    as_unica = _chat(client, headers, f"what is the {_TOKEN} note?")
    assert memory["id"] in {m["id"] for m in as_unica["recalled_memories"]}


def test_memory_store_is_the_same_after_switch(client):
    headers = _owner_headers(client)
    memory = _write_memory(client, headers, f"Shared note about the {_TOKEN}.")
    assert (
        client.post("/api/v1/personas/switch", json={"persona": "unique"}, headers=headers).status_code
        == 200
    )
    listed = client.get("/api/memory", headers=headers)
    assert listed.status_code == 200, listed.text
    assert {m["id"] for m in listed.json()} == {memory["id"]}


# ---------------------------------------------------------------------------
# Name-invocation routing (v3 §3)
# ---------------------------------------------------------------------------


def test_name_address_routes_this_turn_only(client):
    headers = _owner_headers(client)
    # Active is UNICA; addressing UNIQUE answers for this turn only.
    answered = _chat(client, headers, "UNIQUE, tell me a story")
    assert answered["persona"] == "unique"
    assert _v1_current(client, headers) == "unica"

    # Urdu-script address, the other way round.
    assert (
        client.post("/api/v1/personas/switch", json={"persona": "unique"}, headers=headers).status_code
        == 200
    )
    answered_ur = _chat(client, headers, "یونیکا، سلام")
    assert answered_ur["persona"] == "unica"
    assert _v1_current(client, headers) == "unique"


def test_name_switch_request_updates_default(client):
    headers = _owner_headers(client)
    answered = _chat(client, headers, "switch to UNIQUE")
    assert answered["persona"] == "unique"
    assert _v1_current(client, headers) == "unique"

    # Urdu switch request switches back.
    answered_ur = _chat(client, headers, "یونیکا کو بلاؤ")
    assert answered_ur["persona"] == "unica"
    assert _v1_current(client, headers) == "unica"

    # A bare name is a summons.
    answered_bare = _chat(client, headers, "UNIQUE")
    assert answered_bare["persona"] == "unique"
    assert _v1_current(client, headers) == "unique"


def test_mid_sentence_mention_changes_nothing(client):
    headers = _owner_headers(client)
    answered = _chat(client, headers, "Tell UNICA I said hello")
    assert answered["persona"] == "unica"
    assert _v1_current(client, headers) == "unica"
    # A plain message with no name at all is answered by the active persona.
    assert _chat(client, headers, "hello")["persona"] == "unica"


def test_explicit_persona_field_still_wins_over_name(client):
    headers = _owner_headers(client)
    answered = _chat(client, headers, "UNIQUE, hello", persona="unica")
    assert answered["persona"] == "unica"
    assert _v1_current(client, headers) == "unica"


def test_detect_name_invocation_unit_cases():
    cases = [
        ("UNIQUE, tell me a story", ("unique", "address")),
        ("UNICA: what is 2+2?", ("unica", "address")),
        ("switch to UNIQUE", ("unique", "switch")),
        ("Switch to Unica please", ("unica", "switch")),
        ("please switch to unique", ("unique", "switch")),
        ("Can you switch to UNICA?", ("unica", "switch")),
        ("talk to UNIQUE", ("unique", "switch")),
        ("I want to talk to UNICA", ("unica", "switch")),
        ("UNIQUE", ("unique", "switch")),
        ("یونیکا", ("unica", "switch")),
        ("یونیکا، سلام", ("unica", "address")),
        ("یونیک کو بلاؤ", ("unique", "switch")),
        ("مجھے یونیکا سے بات کرنی ہے", ("unica", "switch")),
        ("Hey UNIQUE, hello", ("unique", "address")),
        ("Hey UNICA", ("unica", "switch")),
        ("call UNIQUE", ("unique", "switch")),
    ]
    for message, want in cases:
        found = detect_name_invocation(message)
        assert found is not None, message
        assert (found.persona, found.kind) == want, message
    for message in (
        "Tell UNICA I said hello",
        "hello there",
        "",
        "a unique idea for dinner",
        "Uniqa, hello",  # old spelling is not a standard name
        None,
    ):
        assert detect_name_invocation(message) is None, message


# ---------------------------------------------------------------------------
# Dashboard switcher (Phase 3 dashboard, Phase 4 wiring)
# ---------------------------------------------------------------------------


def test_dashboard_assistants_switcher_calls_v1():
    app_js = open(
        os.path.join(os.path.dirname(__file__), "..", "frontend", "app.js"),
        encoding="utf-8",
    ).read()
    index_html = open(
        os.path.join(os.path.dirname(__file__), "..", "frontend", "index.html"),
        encoding="utf-8",
    ).read()
    assert 'id="personasBtn"' in index_html
    assert "Assistants" in index_html
    assert "openPersonas" in app_js
    assert '"/api/v1/personas"' in app_js
    assert '"/api/v1/personas/switch"' in app_js
    # The unversioned persona endpoints are no longer called by the client.
    assert '"/api/personas"' not in app_js
    assert '"/api/personas/switch"' not in app_js
    # Both personas listed with their voice IDs, current default shown.
    assert "current default" in app_js
    assert "Fallback voice" in app_js
    # Honest limit: live voice switching is Phase 7, not claimed now.
    assert "arrives in Phase 7" in app_js
    assert "no live audio is claimed here" in app_js
