"""Dashboard tests (Master Plan 1, Phase 9, plan §6).

Covers: the dashboard files served at / /app.js /styles.css, the new
GET /api/system/status (real stdlib resource readings, live counts,
provider flags, honest Phase 10/11 feature map) and GET
/api/system/activity (real audit trail) — including the 401/403 paths —
and that serving the dashboard does not shadow /api routes.
"""

from __future__ import annotations


def _register_and_login(client, username="owner", password="OwnerPass1"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


def _guest_headers(client):
    return _register_and_login(client, "guest", "Password123")


def test_dashboard_index_served(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    body = response.text
    assert "UNIQUE AI" in body
    # Every plan §6 panel is present in the markup.
    for marker in (
        "topbar",
        "left-panel",
        "center-panel",
        "right-panel",
        "agent-bar",
        "chatMessages",
        "avatarUnique",
        "avatarUnica",
    ):
        assert marker in body
    # Honest Phase 11 label; the Phase 10 map is real now (see tests/test_map.py).
    assert "Interactive map arrives in Phase 10" not in body
    # Phase 11 built the real voice panel (mic button + state + transcript).
    assert "Voice conversation arrives in Phase 11" not in body
    assert "voiceMicBtn" in body
    assert "Start talking" in body
    assert "voiceTranscript" in body
    # Own avatars only — no Stonic silhouette anywhere in the dashboard.
    assert "silhouette" not in body.lower()
    assert "stonic" not in body.lower()


def test_dashboard_assets_served(client):
    js = client.get("/app.js")
    assert js.status_code == 200
    assert "javascript" in js.headers["content-type"]
    assert "/api/brain/chat" in js.text
    assert "/api/system/status" in js.text
    assert "/api/workspaces/" in js.text
    css = client.get("/styles.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    assert "--navy" in css.text
    assert "silhouette" not in css.text.lower()


def test_dashboard_does_not_shadow_api_routes(client):
    # Unknown /api paths still 404 instead of serving the dashboard page.
    assert client.get("/api/no-such-endpoint").status_code == 404
    assert client.get("/health").status_code == 200


def test_system_status_requires_owner(client):
    assert client.get("/api/system/status").status_code == 401
    _owner_headers(client)  # first registered user is the owner
    guest = _guest_headers(client)
    assert client.get("/api/system/status", headers=guest).status_code == 403


def test_system_status_owner_payload(client):
    headers = _owner_headers(client)
    response = client.get("/api/system/status", headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["database"] == "ok"
    resources = data["resources"]
    assert resources["uptime_seconds"] >= 0
    assert resources["cpu_count"] is None or resources["cpu_count"] >= 1
    # stdlib readings: present on Linux, honestly null elsewhere — never invented.
    assert "memory_total_mb" in resources
    assert "disk_total_gb" in resources
    counts = data["counts"]
    assert counts["users"] == 1
    assert counts["active_sessions"] == 1
    assert counts["audit_events"] >= 1
    assert counts["conversations"] == 0
    assert counts["open_agent_tasks"] == 0
    assert counts["distributed_tasks"] == 0
    # Provider flags describe configuration only — no key material, and
    # the response shape is exactly the public ProviderResponse fields.
    assert isinstance(data["providers"], list)
    assert data["providers"], "at least the mock provider is described"
    assert all(
        set(p) == {"name", "model", "active", "configured", "vision", "streaming"}
        for p in data["providers"]
    )
    assert data["secrets_encrypted"] is True  # conftest sets UNIQUE_AI_SECRET_KEY
    # Seven workspaces, all closed before any use.
    assert [w["agent"] for w in data["workspaces"]] == [
        "ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS",
    ]
    assert all(w["status"] == "closed" for w in data["workspaces"])
    # Honest feature map: the map is available (Phase 10); voice is available (Phase 11).
    assert data["features"]["interactive_map"]["available"] is True
    assert data["features"]["interactive_map"]["phase"] == 10
    assert data["features"]["voice_conversation"]["available"] is True
    assert data["features"]["voice_conversation"]["phase"] == 11


def test_system_status_counts_follow_activity(client):
    headers = _owner_headers(client)
    # One chat turn creates a conversation + audit-visible activity.
    chat = client.post(
        "/api/brain/chat",
        json={"message": "What is the capital of France?"},
        headers=headers,
    )
    assert chat.status_code == 200
    data = client.get("/api/system/status", headers=headers).json()
    assert data["counts"]["conversations"] == 1
    assert data["counts"]["audit_events"] >= 2


def test_system_activity_requires_owner(client):
    assert client.get("/api/system/activity").status_code == 401
    _owner_headers(client)  # first registered user is the owner
    guest = _guest_headers(client)
    assert client.get("/api/system/activity", headers=guest).status_code == 403


def test_system_activity_lists_real_audit_events(client):
    headers = _owner_headers(client)
    response = client.get("/api/system/activity", headers=headers)
    assert response.status_code == 200
    entries = response.json()
    assert entries, "register + login wrote audit rows"
    assert all("event" in e and "created_at" in e for e in entries)
    events = [e["event"] for e in entries]
    assert any("login" in event for event in events)
    # Newest first.
    ids = [e["id"] for e in entries]
    assert ids == sorted(ids, reverse=True)
    # Limit is honoured and capped.
    limited = client.get("/api/system/activity?limit=1", headers=headers).json()
    assert len(limited) == 1
