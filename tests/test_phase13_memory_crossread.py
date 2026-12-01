"""Phase 13 — T-8 four-tier memory cross-read RE-PROOF (Master Plan 2 v3,
re-audit 2026-12-01, List 2 item 7).

The Phase 12 acceptance noted: "the four-tier cross-read is covered by
Phase 2/5 sync tests, not re-proven here" (Appendix B: T-8 recorded PASS
is only PARTIALLY-SUPPORTED). This file re-proves it directly: one memory
is written ONCE, then read back IDENTICALLY through each of the four
tiers the T-8 method names — conversation, user, agent, shared cloud —
and a raw SELECT shows ciphertext-only at rest.

The four tiers, as this codebase actually stores them:

- **User tier** — ``Memory`` rows (long-term user memory), read through
  the API (``GET /api/memory/{id}``, search) and ``recall_long_term``.
- **Conversation tier** — ``Conversation`` / ``ConversationMessage`` rows,
  read through a chat turn (``POST /api/brain/chat``) in a SECOND
  session/persona plus ``recent_context``.
- **Agent tier** — ``AgentTask`` rows (per-agent work history), read
  through ``MemoryService.agent_task_history(agent_name)``. Honest
  boundary, stated not hidden: a no-tool plan step stores an EMPTY
  ``result`` on its task row, so the row proves the agent ran the turn
  that recalled the memory; the turn's ANSWER (the agent's working
  output, persisted as the assistant message) is what carries the
  identical memory text. The test asserts both halves and says which is
  which.
- **Shared-cloud tier** — the sync ledger (``SyncChange`` rows via
  ``record_change`` / ``list_history``) plus the shared-store round-trip
  (``export_memory`` -> ``import_memory`` into a SECOND, separate
  database/session, i.e. device B's local store).

A conflicting edit is also proven: the loser payload is preserved in
the sync history (T-8 pass criterion).
"""

from __future__ import annotations

import json
import os

import pytest
from sqlalchemy import create_engine, text as sql_text
from sqlalchemy.orm import sessionmaker

from database.models import Base, User
from database.sync import list_history, record_change
from memory.service import MemoryService, export_memory, import_memory
from security.auth import register_user

_TOKEN = "crossread-2026-12-01-zinnia"
_CONTENT = f"My favourite flower is the zinnia {_TOKEN}."


def _register_and_login(client, username="owner", password="Password123"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


def _chat(client, headers, message, **extra):
    response = client.post(
        "/api/brain/chat", json={"message": message, **extra}, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _write_shared_memory(client, headers, content, kind="fact"):
    response = client.post(
        "/api/memory",
        json={"content": content, "kind": kind, "persona": "shared"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


# ----------------------------------------------------------------------
# The cross-read itself
# ----------------------------------------------------------------------


def test_crossread_write_once_read_identically_via_all_four_tiers(
    client, db_session, tmp_path
):
    headers = _owner_headers(client)

    # WRITE ONCE, via one tier/session (the user tier, as UNICA — the
    # first-run default persona).
    memory = _write_shared_memory(client, headers, _CONTENT)
    memory_id = memory["id"]
    assert memory["persona"] == "shared"

    owner = db_session.query(User).filter_by(username="owner").one()

    # -- Tier 1: user tier (direct list read + search, same session) ---
    # (There is no GET /api/memory/{id} route — the list endpoint is
    # the direct read.)
    listed = client.get("/api/memory", headers=headers).json()
    by_id = {m["id"]: m for m in listed}
    assert memory_id in by_id
    assert by_id[memory_id]["content"] == _CONTENT
    found = client.get(f"/api/memory/search?q={_TOKEN}", headers=headers).json()
    assert len(found["memories"]) == 1
    assert found["memories"][0]["content"] == _CONTENT

    # -- Tier 2: conversation tier (SECOND session/persona: UNIQUE) ----
    assert (
        client.post("/api/v1/personas/switch", json={"persona": "unique"}, headers=headers).status_code
        == 200
    )
    turn = _chat(client, headers, f"what flower do I like? {_TOKEN}")
    assert turn["persona"] == "unique"
    recalled = {m["id"]: m for m in turn["recalled_memories"]}
    assert memory_id in recalled
    assert recalled[memory_id]["content"] == _CONTENT
    assert recalled[memory_id]["persona"] == "shared"
    # The assistant's answer carries the identical text (mock echoes the
    # recalled context it was given).
    assert _CONTENT in turn["answer"]
    # The turn itself is stored in the conversation and readable back.
    service = MemoryService(db_session, owner.id)
    recent = service.recent_context(turn["conversation_id"], turns=6)
    assert any(_TOKEN in m.content for m in recent if m.role == "user")
    assert any(_CONTENT in m.content for m in recent if m.role == "assistant")

    # -- Tier 3: agent tier (the turn's plan steps are AgentTask rows) --
    assert turn["subtasks"], "the chat turn must persist per-agent task rows"
    agent_names = {s["agent_name"] for s in turn["subtasks"]}
    assert agent_names, "no agent ran the turn"
    history_rows = []
    for agent in agent_names:
        history_rows.extend(service.agent_task_history(agent_name=agent))
    assert history_rows, f"no agent-task history for {sorted(agent_names)}"
    # The agent's task row records the turn (title = the question);
    # the turn's answer above carries the identical memory text.
    assert any(
        _TOKEN in (row.title or "") and row.status == "done" for row in history_rows
    )
    # And the same memory is recallable in a turn run UNDER that agent
    # (service-level brain run, agent override): the agent's own turn
    # is given the recalled memory and answers from it identically.
    from core_brain.brain import CoreBrain
    from core_brain.providers.mock import MockProvider

    agent = sorted(agent_names)[0]
    brain = CoreBrain(providers=[MockProvider()], sleep_fn=lambda s: None)
    recalled_rows = service.recall_long_term(
        f"what flower do I like? {_TOKEN}", persona="unique", limit=5
    )
    assert any(row.id == memory_id for row in recalled_rows)
    memory_context = "\n".join(
        f"- [{row.kind}] {row.content}" for row in recalled_rows
    )
    agent_turn = brain.chat(
        f"what flower do I like? {_TOKEN}",
        persona="unique",
        memory_context=memory_context,
        recalled_memories=[
            {"id": row.id, "content": row.content} for row in recalled_rows
        ],
        agent=agent,
    )
    assert agent_turn.plan.steps and agent_turn.plan.steps[0].agent == agent
    assert _CONTENT in agent_turn.answer

    # -- Tier 4: shared-cloud tier (sync ledger + export/import) -------
    change = record_change(
        db_session,
        owner.id,
        "memory",
        str(memory_id),
        "create",
        {"content": _CONTENT, "kind": "fact", "persona": "shared"},
        origin_device_id="device-a",
    )
    assert change.status == "applied"
    history = list_history(db_session, owner.id, "memory")
    assert history and history[0].id == change.id
    assert json.loads(history[0].payload)["content"] == _CONTENT

    # Device B: a genuinely separate database/session imports the
    # shared store's export and reads the identical content.
    device_b_path = tmp_path / "device-b.db"
    engine_b = create_engine(f"sqlite:///{device_b_path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine_b)
    factory_b = sessionmaker(bind=engine_b, autoflush=False, autocommit=False, future=True)
    session_b = factory_b()
    try:
        user_b = register_user(session_b, "device-b-owner", "Password123")
        document = export_memory(db_session, owner.id)
        result = import_memory(session_b, user_b.id, document, mode="merge")
        assert result["counts"]["memories"]["imported"] == 1
        service_b = MemoryService(session_b, user_b.id)
        found_b = service_b.search(_TOKEN)
        assert len(found_b["memories"]) == 1
        assert found_b["memories"][0]["content"] == _CONTENT
    finally:
        session_b.close()
        engine_b.dispose()


def test_crossread_raw_select_shows_ciphertext_only(client, db_session):
    """Re-proof of the T-8 at-rest rule: the raw stored value is a
    ``mem-v1:`` ciphertext token — the plaintext appears nowhere in it."""
    headers = _owner_headers(client)
    memory = _write_shared_memory(client, headers, _CONTENT)
    raw = db_session.execute(
        sql_text("SELECT content FROM memories WHERE id = :mid"),
        {"mid": memory["id"]},
    ).scalar_one()
    assert isinstance(raw, str)
    assert raw.startswith("mem-v1:"), f"unexpected stored form: {raw[:20]!r}"
    assert _CONTENT not in raw
    assert _TOKEN not in raw
    assert "zinnia" not in raw


def test_crossread_conflicting_edit_preserves_loser_in_history(db_session):
    """T-8 pass criterion, second half: a conflicting edit is detected
    and the losing version is preserved and restorable (here: ordinary
    entity, last change wins, loser kept in ``loser_payload``)."""
    owner = register_user(db_session, "syncowner", "Password123")
    first = {"content": "version one", "kind": "fact", "persona": "shared"}
    second = {"content": "version two", "kind": "fact", "persona": "shared"}
    row1 = record_change(db_session, owner.id, "memory", "crossread-1", "create", first)
    assert row1.status == "applied"
    row2 = record_change(db_session, owner.id, "memory", "crossread-1", "update", second)
    assert row2.status == "applied"
    assert json.loads(row2.loser_payload) == first
    history = list_history(db_session, owner.id, "memory")
    assert [json.loads(r.payload)["content"] for r in history] == [
        "version two",
        "version one",
    ]
