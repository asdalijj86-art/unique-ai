"""Phase 14 — full user-journey integration tests (Master Plan 1, §17/§18).

Covers the cross-phase flow that no earlier phase tested end to end:
register -> chat -> memory -> voice settings -> persona switch -> agent
task -> distributed task -> workspace status -> map vendor files ->
integration draft (nothing sent) -> full backup -> delete -> restore ->
Master Lock -> unlock -> chat works again.

All of it runs against the mock provider with a throwaway SQLite DB
(the ``client`` fixture in conftest.py); no live browser, no network,
no credentials, no audio. The live-browser / live-render half of the
journey is proven by ``scripts/verify_final.py`` instead.
"""

from __future__ import annotations

import os

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _owner_headers(client):
    client.post(
        "/api/auth/register",
        json={"username": "owner", "password": "Password123"},
    )
    resp = client.post(
        "/api/auth/login", json={"username": "owner", "password": "Password123"}
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_full_user_journey_end_to_end(client):
    headers = _owner_headers(client)

    # --- 1. Brain chat (Phase 3/4): mock provider answers, persona unica.
    resp = client.post(
        "/api/brain/chat",
        json={"message": "What is the capital of France?"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert "Paris" in resp.json()["answer"]
    assert resp.json()["persona"] == "unica"

    # --- 2. Memory (Phase 5): store a fact, find it again by search.
    resp = client.post(
        "/api/memory",
        json={"kind": "fact", "title": "Favourite city", "content": "Muscat is the capital of Oman."},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    memory_id = resp.json()["id"]
    resp = client.get("/api/memory/search", params={"q": "Muscat"}, headers=headers)
    assert resp.status_code == 200
    assert any(m["id"] == memory_id for m in resp.json()["memories"])

    # --- 3. Voice settings (Phase 11): persist per-persona settings.
    resp = client.post(
        "/api/voice/settings",
        json={"persona": "unica", "rate": 1.25, "volume": 0.8},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["rate"] == 1.25
    assert resp.json()["volume"] == 0.8
    resp = client.get("/api/voice/status", headers=headers)
    assert resp.status_code == 200
    personas = {p["name"]: p for p in resp.json()["personas"]}
    assert personas["unica"]["voice_id"] == "ur-PK-UzmaNeural"
    assert personas["unique"]["voice_id"] == "ur-PK-AsadNeural"

    # --- 4. Persona switch (Phase 4): lossless, chat keeps working.
    resp = client.post(
        "/api/personas/switch", json={"persona": "unique"}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    resp = client.post(
        "/api/brain/chat",
        json={"message": "What is the capital of France?"},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["persona"] == "unique"
    # The Phase 5 memory is still there after the switch.
    resp = client.get("/api/memory/search", params={"q": "Muscat"}, headers=headers)
    assert any(m["id"] == memory_id for m in resp.json()["memories"])
    client.post("/api/personas/switch", json={"persona": "unica"}, headers=headers)

    # --- 5. Agents + task distribution (Phases 6/7).
    resp = client.get("/api/agents", headers=headers)
    assert resp.status_code == 200
    assert [a["name"] for a in resp.json()] == [
        "ORION",
        "NOVA",
        "PIXEL",
        "ATLAS",
        "NEXUS",
        "QUANTUM",
        "CHRONOS",
    ]
    resp = client.post(
        "/api/agents/NEXUS/task",
        json={"title": "Capital check", "payload": {"request": "What is the capital of France?"}},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "done"
    resp = client.post(
        "/api/tasks/distribute",
        json={
            "request": (
                "research solar panels then write python code to compare prices "
                "then remind me tomorrow to buy them"
            )
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["subtasks"]) == 3
    assert [s["agent_name"] for s in resp.json()["subtasks"]] == ["ORION", "NEXUS", "CHRONOS"]
    assert resp.json()["progress"]["percent"] == 100

    # --- 6. Workspaces (Phase 8): all seven exist, all closed, no
    # browser launched by merely listing them.
    resp = client.get("/api/workspaces", headers=headers)
    assert resp.status_code == 200
    assert len(resp.json()) == 7
    assert all(w["status"] == "closed" for w in resp.json())

    # --- 7. Map (Phase 10): vendored MapLibre files + dashboard serve.
    for path in ("/", "/app.js", "/styles.css", "/vendor/maplibre-gl.js", "/vendor/maplibre-gl.css"):
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert len(resp.content) > 0, path
    resp = client.get("/api/system/status", headers=headers)
    assert resp.status_code == 200
    features = resp.json()["features"]
    assert features["interactive_map"]["available"] is True
    assert features["interactive_map"]["phase"] == 10
    assert features["voice_conversation"]["available"] is True
    assert features["integrations"]["available"] is True
    assert features["security_master_lock"]["available"] is True

    # --- 8. Integrations (Phase 12): list + draft, nothing sent.
    resp = client.get("/api/integrations", headers=headers)
    assert resp.status_code == 200
    names = [i["name"] for i in resp.json()]
    assert names == [
        "whatsapp",
        "facebook",
        "instagram",
        "tiktok",
        "youtube",
        "gmail",
        "drive",
        "calendar",
    ]
    assert all(i["status"] == "needs-credentials" for i in resp.json())
    resp = client.post(
        "/api/integrations/whatsapp/draft",
        json={
            "action": "send_message",
            "payload": {"to": "+96812345678", "body": "Journey test — never sent."},
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "pending"
    draft_id = resp.json()["id"]
    # Confirm without credentials is honestly refused; the draft survives.
    resp = client.post(
        "/api/integrations/whatsapp/confirm",
        json={"draft_id": draft_id},
        headers=headers,
    )
    assert resp.status_code == 409, resp.text
    resp = client.get("/api/integrations/whatsapp/drafts", headers=headers)
    assert any(d["id"] == draft_id and d["status"] == "pending" for d in resp.json())

    # --- 9. Backup (Phase 13): full backup, wipe the memory, restore it.
    resp = client.get("/api/security/backup", headers=headers)
    assert resp.status_code == 200, resp.text
    envelope = resp.json()
    assert envelope["format"] == "unique-ai-full-backup"
    assert envelope["encrypted"] is True  # conftest sets a Fernet key
    assert "credential" not in str(envelope).lower().replace("credentials", "")
    resp = client.delete(f"/api/memory/{memory_id}?confirm=true", headers=headers)
    assert resp.status_code == 200, resp.text
    resp = client.get("/api/memory/search", params={"q": "Muscat"}, headers=headers)
    assert not any(m["id"] == memory_id for m in resp.json()["memories"])
    resp = client.post(
        "/api/security/restore",
        json={"backup": envelope, "mode": "merge", "confirm": True, "backup_id": envelope["id"]},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["memory"]["counts"]["memories"]["imported"] == 1
    resp = client.get("/api/memory/search", params={"q": "Muscat"}, headers=headers)
    assert any(m["id"] == memory_id for m in resp.json()["memories"])

    # --- 10. Master Lock (Phase 13): stop -> mutating APIs refuse 423
    # -> unlock -> chat works again.
    resp = client.post(
        "/api/security/emergency-stop", json={"confirm": True}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    resp = client.get("/api/security/status", headers=headers)
    assert resp.json()["locked"] is True
    resp = client.post(
        "/api/brain/chat",
        json={"message": "What is the capital of France?"},
        headers=headers,
    )
    assert resp.status_code == 423, resp.text
    resp = client.post("/api/security/unlock", json={"confirm": True}, headers=headers)
    assert resp.status_code == 200, resp.text
    resp = client.post(
        "/api/brain/chat",
        json={"message": "What is the capital of France?"},
        headers=headers,
    )
    assert resp.status_code == 200
    assert "Paris" in resp.json()["answer"]

    # --- 11. Audit trail (Phase 13): the journey left its marks.
    resp = client.get(
        "/api/security/audit", params={"limit": 100}, headers=headers
    )
    assert resp.status_code == 200
    events = [e["event"] for e in resp.json()["events"]]
    for expected in (
        "security.backup_created",
        "security.backup_restored",
        "security.emergency_stop",
        "security.unlocked",
        "integration.draft_created",
    ):
        assert expected in events, expected


def test_old_node_app_is_gone():
    """Phase 14 cleanup: the superseded Node backend must not be back.

    ``server/`` (old Express backend + its built ``dist/`` output) and
    ``client/`` (old React front, removed in Phase 9) do not fit the
    plan's Python/FastAPI stack and nothing in the new code imports
    them — see documentation/installation.md § "What was removed".
    """
    assert not os.path.exists(os.path.join(REPO_ROOT, "server")), "server/ is back"
    assert not os.path.exists(os.path.join(REPO_ROOT, "client")), "client/ is back"
