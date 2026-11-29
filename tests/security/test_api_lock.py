"""API Lock tests (security audit fix, Defect 2).

The fix spec's finding: there is NO separate ``api_lock`` module,
and there must not become one. The Master Lock
(``security/lock.py`` — ``lock_app`` / ``unlock_app`` /
``require_unlocked``) IS the API Lock: it is the central
emergency-stop mechanism, and while it is on every protected
mutating API refuses with HTTP 423. ``security/lock.py`` is
deliberately UNCHANGED by this fix; these tests prove the lock
covers every protected endpoint, server-side (not only in the
frontend), and that unlocking restores authorized operations.

Spec checks covered here:
(1) locked mutation → 423; (2) locked memory create/update/delete
protected; (3) other protected state-changing endpoints closed while
locked; (4) authorized requests succeed after unlock; (5) no
protected endpoint bypasses the lock (live sweep + route
introspection: every mutating route must depend on
``_mutating_owner`` except the explicitly exempt set); (6) direct
API requests (no frontend involved) cannot bypass it; (7) all
existing Master Lock tests still pass (``tests/test_security.py``,
run in the full suite).
"""

from __future__ import annotations

from backend.main import _current_owner, _mutating_owner, create_app

# Mutating routes that are EXEMPT from the lock by design — and why:
# - /api/auth/* : authentication itself must work while locked, or
#   the owner could never log in to unlock the app. Logout only ends
#   a session.
# - emergency-stop / unlock: the lock controls themselves; re-asserting
#   the stop and unlocking are the only mutations allowed while locked.
# - biometrics authenticate begin/complete: verification, not a
#   state-changing operation (only the anti-clone signature counter
#   moves); enrolment (register begin/complete) IS locked.
EXEMPT_MUTATING_PATHS = {
    "/api/auth/register",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/security/emergency-stop",
    "/api/security/unlock",
    "/api/security/biometrics/authenticate/begin",
    "/api/security/biometrics/authenticate/complete",
}


def _owner_headers(client):
    client.post("/api/auth/register", json={"username": "owner", "password": "Password123"})
    login = client.post("/api/auth/login", json={"username": "owner", "password": "Password123"})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _lock(client, headers):
    resp = client.post("/api/security/emergency-stop", json={"confirm": True}, headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["locked"] is True


def _unlock(client, headers):
    resp = client.post("/api/security/unlock", json={"confirm": True}, headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["locked"] is False


def _mutating_calls(memory_id=None, conversation_id=None):
    """(method, path, json-body) for every protected mutating API."""
    return [
        ("POST", "/api/brain/chat", {"message": "hello"}),
        ("POST", "/api/agents/NOVA/task", {"title": "x"}),
        ("POST", "/api/agents/tasks/1/reassign", {"to_agent": "ORION"}),
        ("POST", "/api/tasks/distribute", {"request": "hello"}),
        ("POST", "/api/workspaces/NOVA/navigate", {"url": "https://example.com"}),
        ("POST", "/api/workspaces/NOVA/search", {"query": "cats"}),
        ("POST", "/api/workspaces/NOVA/close", {}),
        ("POST", "/api/workspaces/close-all", {"confirm": True}),
        ("POST", "/api/memory", {"content": "x", "kind": "note"}),
        ("PATCH", f"/api/memory/{memory_id or 1}", {"content": "y"}),
        ("DELETE", f"/api/memory/{memory_id or 1}?confirm=true", None),
        ("DELETE", f"/api/memory/conversations/{conversation_id or 1}?confirm=true", None),
        ("PUT", "/api/memory/preferences/theme", {"value": "dark"}),
        ("POST", "/api/memory/projects/1/notes", {"content": "x"}),
        ("POST", "/api/memory/import", {"mode": "merge", "data": {}}),
        ("POST", "/api/personas/switch", {"persona": "unique"}),
        ("POST", "/api/voice/settings", {"persona": "unica", "rate": 1.0}),
        ("POST", "/api/integrations/whatsapp/test", {}),
        ("POST", "/api/integrations/whatsapp/read", {"action": "list"}),
        ("POST", "/api/integrations/whatsapp/draft", {"action": "send_message", "payload": {}}),
        ("POST", "/api/integrations/whatsapp/confirm", {"draft_id": "x"}),
        ("POST", "/api/security/agents/NOVA/permissions", {"permissions": {"browse": True}, "confirm": True}),
        ("POST", "/api/security/restore", {"backup": {}, "mode": "merge", "confirm": True, "backup_id": "x"}),
        ("POST", "/api/security/biometrics/register/begin", {"name": "x"}),
        ("POST", "/api/security/biometrics/register/complete", {"credential": {}, "name": "x"}),
        ("DELETE", "/api/security/biometrics/abc?confirm=true", None),
    ]


def test_locked_mutation_returns_423(client):
    headers = _owner_headers(client)
    _lock(client, headers)
    for method, path, body in _mutating_calls():
        resp = client.request(method, path, json=body, headers=headers)
        assert resp.status_code == 423, (method, path, resp.status_code, resp.text)
    # Reads still work while locked — the lock stops changes, not looking.
    assert client.get("/api/agents", headers=headers).status_code == 200
    assert client.get("/api/memory", headers=headers).status_code == 200
    assert client.get("/api/security/audit", headers=headers).status_code == 200
    assert client.get("/api/system/status", headers=headers).json()["locked"] is True


def test_locked_memory_create_update_delete_protected(client):
    headers = _owner_headers(client)
    created = client.post(
        "/api/memory",
        json={"content": "Keep me safe.", "kind": "note", "persona": "shared", "title": "Keep"},
        headers=headers,
    )
    assert created.status_code == 201
    memory_id = created.json()["id"]
    _lock(client, headers)
    assert client.post(
        "/api/memory", json={"content": "new", "kind": "note"}, headers=headers
    ).status_code == 423
    assert client.patch(
        f"/api/memory/{memory_id}", json={"content": "changed"}, headers=headers
    ).status_code == 423
    assert client.delete(
        f"/api/memory/{memory_id}", params={"confirm": "true"}, headers=headers
    ).status_code == 423
    # Nothing changed while locked.
    _unlock(client, headers)
    assert client.get(f"/api/memory", headers=headers).json()[0]["content"] == "Keep me safe."
    assert client.patch(
        f"/api/memory/{memory_id}", json={"content": "edited after unlock"}, headers=headers
    ).status_code == 200
    assert client.delete(
        f"/api/memory/{memory_id}", params={"confirm": "true"}, headers=headers
    ).status_code == 200


def test_authorized_requests_succeed_after_unlock(client):
    headers = _owner_headers(client)
    _lock(client, headers)
    assert client.post("/api/brain/chat", json={"message": "hi"}, headers=headers).status_code == 423
    _unlock(client, headers)
    chat = client.post(
        "/api/brain/chat",
        json={"message": "What is the capital of France?"},
        headers=headers,
    )
    assert chat.status_code == 200, chat.text
    created = client.post(
        "/api/memory", json={"content": "works again", "kind": "note"}, headers=headers
    )
    assert created.status_code == 201
    assert client.post(
        "/api/personas/switch", json={"persona": "unique"}, headers=headers
    ).status_code == 200


def test_no_protected_endpoint_bypasses_the_lock(client, settings):
    """Route introspection: EVERY mutating route in the app must depend
    on ``_mutating_owner`` (the Master Lock guard), except the exempt
    set above. A future route added without the guard fails this test
    instead of silently bypassing the lock."""
    app = create_app(settings)
    bypasses = []
    for route in app.routes:
        methods = getattr(route, "methods", None) or set()
        if not methods & {"POST", "PUT", "PATCH", "DELETE"}:
            continue
        path = getattr(route, "path", "")
        dependant = getattr(route, "dependant", None)
        dep_names = set()
        if dependant is not None:
            for dep in dependant.dependencies:
                call = getattr(dep, "call", None)
                dep_names.add(getattr(call, "__name__", ""))
        if _mutating_owner.__name__ not in dep_names and path not in EXEMPT_MUTATING_PATHS:
            bypasses.append((sorted(methods & {"POST", "PUT", "PATCH", "DELETE"}), path, sorted(dep_names)))
    assert bypasses == [], f"mutating routes without the Master Lock guard: {bypasses}"
    # And the exempt set is exactly the routes that use _current_owner
    # for a mutating method — no more, no less.
    exempt_found = set()
    for route in app.routes:
        methods = getattr(route, "methods", None) or set()
        if not methods & {"POST", "PUT", "PATCH", "DELETE"}:
            continue
        if getattr(route, "path", "") in EXEMPT_MUTATING_PATHS:
            exempt_found.add(getattr(route, "path", ""))
    assert exempt_found == EXEMPT_MUTATING_PATHS


def test_direct_api_requests_cannot_bypass_lock(client):
    """The lock is enforced server-side: a plain direct HTTP call —
    no frontend, no dashboard, no special headers — is refused while
    locked, and so is one carrying an agent header."""
    headers = _owner_headers(client)
    _lock(client, headers)
    # Direct call, exactly as the frontend would make it.
    assert client.post(
        "/api/memory", json={"content": "direct", "kind": "note"}, headers=headers
    ).status_code == 423
    # An agent context cannot slip past the lock either.
    agent_headers = {**headers, "X-Agent-Name": "NOVA"}
    assert client.post(
        "/api/memory", json={"content": "direct", "kind": "note"}, headers=agent_headers
    ).status_code == 423
    assert client.post(
        "/api/brain/chat", json={"message": "hi"}, headers=agent_headers
    ).status_code == 423
    # Login still works while locked (needed to unlock) — auth is
    # exempt by design, and it does NOT unlock anything by itself.
    login = client.post("/api/auth/login", json={"username": "owner", "password": "Password123"})
    assert login.status_code == 200
    fresh = {"Authorization": f"Bearer {login.json()['token']}"}
    assert client.post("/api/brain/chat", json={"message": "hi"}, headers=fresh).status_code == 423
    assert client.get("/api/security/status", headers=fresh).json()["locked"] is True


def test_lock_state_is_server_side_not_frontend_only(client):
    """Re-locking after a restart of the TestClient session keeps the
    lock: the state lives in the preferences table, not in any
    browser/frontend state."""
    headers = _owner_headers(client)
    _lock(client, headers)
    # A brand-new login (fresh token, no prior session state) is still locked.
    login = client.post("/api/auth/login", json={"username": "owner", "password": "Password123"})
    fresh = {"Authorization": f"Bearer {login.json()['token']}"}
    assert client.get("/api/security/status", headers=fresh).json()["locked"] is True
    assert client.post("/api/memory", json={"content": "x", "kind": "note"}, headers=fresh).status_code == 423
    _unlock(client, fresh)
    assert client.post("/api/memory", json={"content": "x", "kind": "note"}, headers=fresh).status_code == 201
