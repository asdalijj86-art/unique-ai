"""Live browser workspace API tests (Master Plan 1, Phase 8, plan §5).

Covers: GET /api/workspaces, GET /api/workspaces/{agent}, POST
/api/workspaces/{agent}/navigate, POST /api/workspaces/{agent}/search,
GET /api/workspaces/{agent}/screenshot, POST /api/workspaces/{agent}/close
— including the 404 / 400 / 401 / 403 paths and the live round-trip
(real page load, real search with results stored on the agent task row,
real PNG screenshot).

The app's workspace profiles are redirected to a throwaway directory
by the autouse fixture below (the app reads
``UNIQUE_AI_WORKSPACE_DIR`` when its Settings are built).
"""

from __future__ import annotations

import pytest

from database.models import AgentTask


@pytest.fixture(autouse=True)
def _workspace_dir_in_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "UNIQUE_AI_WORKSPACE_DIR", str(tmp_path / "workspaces")
    )


def _register_and_login(client, username="owner", password="Password123"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


def _guest_headers(client):
    return _register_and_login(client, "guest", "Password123")


def test_workspace_endpoints_require_auth(client):
    assert client.get("/api/workspaces").status_code == 401
    assert client.get("/api/workspaces/NOVA").status_code == 401
    assert client.post(
        "/api/workspaces/NOVA/navigate", json={"url": "https://example.com"}
    ).status_code == 401
    assert client.post(
        "/api/workspaces/NOVA/search", json={"query": "test"}
    ).status_code == 401
    assert client.get("/api/workspaces/NOVA/screenshot").status_code == 401
    assert client.post("/api/workspaces/NOVA/close").status_code == 401


def test_workspace_endpoints_are_owner_only(client):
    _owner_headers(client)
    guest = _guest_headers(client)
    assert client.get("/api/workspaces", headers=guest).status_code == 403
    assert client.get("/api/workspaces/NOVA", headers=guest).status_code == 403
    assert client.post(
        "/api/workspaces/NOVA/navigate",
        json={"url": "https://example.com"},
        headers=guest,
    ).status_code == 403
    assert client.post(
        "/api/workspaces/NOVA/search", json={"query": "test"}, headers=guest
    ).status_code == 403
    assert client.get(
        "/api/workspaces/NOVA/screenshot", headers=guest
    ).status_code == 403
    assert client.post("/api/workspaces/NOVA/close", headers=guest).status_code == 403


def test_list_workspaces_returns_seven_closed(client, tmp_path):
    headers = _owner_headers(client)
    response = client.get("/api/workspaces", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert [w["agent"] for w in body] == [
        "ORION",
        "NOVA",
        "PIXEL",
        "ATLAS",
        "NEXUS",
        "QUANTUM",
        "CHRONOS",
    ]
    assert all(w["status"] == "closed" for w in body)
    assert all(
        w["profile_dir"].startswith(str(tmp_path / "workspaces"))
        for w in body
    )
    assert all(w["result_count"] == 0 for w in body)


def test_get_unknown_workspace_is_404(client):
    headers = _owner_headers(client)
    assert client.get("/api/workspaces/DANIAL", headers=headers).status_code == 404
    assert client.post(
        "/api/workspaces/DANIAL/navigate",
        json={"url": "https://example.com"},
        headers=headers,
    ).status_code == 404
    assert client.post(
        "/api/workspaces/DANIAL/search", json={"query": "x"}, headers=headers
    ).status_code == 404
    assert client.get(
        "/api/workspaces/DANIAL/screenshot", headers=headers
    ).status_code == 404
    assert client.post("/api/workspaces/DANIAL/close", headers=headers).status_code == 404


def test_get_one_workspace(client):
    headers = _owner_headers(client)
    response = client.get("/api/workspaces/NOVA", headers=headers)
    assert response.status_code == 200
    assert response.json()["agent"] == "NOVA"
    assert response.json()["status"] == "closed"


def test_navigate_bad_input_is_400(client):
    headers = _owner_headers(client)
    for bad in ({}, {"url": ""}, {"url": "   "}, {"url": "example.com"}, {"url": "ftp://x/y"}):
        assert client.post(
            "/api/workspaces/NOVA/navigate", json=bad, headers=headers
        ).status_code == 400


def test_search_bad_input_is_400(client):
    headers = _owner_headers(client)
    for bad in (
        {},
        {"query": ""},
        {"query": "   "},
        {"query": "test", "engine": "google"},
    ):
        assert client.post(
            "/api/workspaces/NOVA/search", json=bad, headers=headers
        ).status_code == 400


def test_navigate_example_com_live(client):
    """Live round-trip: NOVA's real browser loads example.com."""
    headers = _owner_headers(client)
    response = client.post(
        "/api/workspaces/NOVA/navigate",
        json={"url": "https://example.com"},
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["agent"] == "NOVA"
    assert body["status"] == "ready"
    assert body["current_title"] == "Example Domain"
    assert body["current_url"] == "https://example.com/"
    assert body["tabs"][0]["url"] == "https://example.com/"
    listed = client.get("/api/workspaces", headers=headers).json()
    nova = [w for w in listed if w["agent"] == "NOVA"][0]
    assert nova["status"] == "ready"
    assert nova["current_title"] == "Example Domain"


def test_search_wikipedia_live_stores_task_row(client, db_session):
    """Live round-trip: ORION's own workspace searches Wikipedia and
    the real result titles/URLs are stored on ORION's agent task row."""
    headers = _owner_headers(client)
    response = client.post(
        "/api/workspaces/ORION/search",
        json={"query": "photosynthetic quantum coherence", "engine": "wikipedia"},
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["agent"] == "ORION"
    assert body["engine"] == "wikipedia"
    assert body["status"] == "ready"
    assert body["task_status"] == "done"
    assert body["task_id"] is not None
    assert body["result_count"] >= 3
    titles = [entry["title"] for entry in body["results"]]
    assert "Quantum biology" in titles
    assert all(
        entry["url"].startswith("https://en.wikipedia.org/wiki/")
        for entry in body["results"]
    )
    row = db_session.query(AgentTask).filter_by(id=body["task_id"]).one()
    assert row.agent_name == "ORION"
    assert row.status == "done"
    assert "Quantum biology" in row.result
    assert "https://en.wikipedia.org/wiki/Quantum_biology" in row.result


def test_screenshot_live_is_a_real_png(client):
    """Live round-trip: a real PNG of the rendered page."""
    headers = _owner_headers(client)
    client.post(
        "/api/workspaces/PIXEL/navigate",
        json={"url": "https://example.com"},
        headers=headers,
    )
    response = client.get("/api/workspaces/PIXEL/screenshot", headers=headers)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(response.content) > 5000
    state = client.get("/api/workspaces/PIXEL", headers=headers).json()
    assert state["screenshot_count"] == 1


def test_close_workspace(client):
    """Close drops the context; the workspace reports closed."""
    headers = _owner_headers(client)
    client.post(
        "/api/workspaces/ATLAS/navigate",
        json={"url": "https://example.com"},
        headers=headers,
    )
    assert client.get("/api/workspaces/ATLAS", headers=headers).json()["status"] == "ready"
    response = client.post("/api/workspaces/ATLAS/close", headers=headers)
    assert response.status_code == 200
    assert response.json()["status"] == "closed"
    assert response.json()["tabs"] == []
    # Closing an already-closed workspace is still a clean 200.
    again = client.post("/api/workspaces/ATLAS/close", headers=headers)
    assert again.status_code == 200
    assert again.json()["status"] == "closed"
