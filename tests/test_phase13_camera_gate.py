"""Camera save/upload permission gate tests (Master Plan 2 v3, Phase 13, §15).

Re-audit List 2 item 35: the gate was MISSING — the Camera drawer said
"no capture path at all" and "that step is not built yet". Phase 13
builds the gate (``security/camera_gate.py`` + the frontend gate in
``frontend/app.js``). These tests prove:

- store level: no grant -> denied, grant -> allowed, revoke -> denied,
  per-user isolation, bad kind rejected, corrupt/unreadable store
  fails closed (denied, never allowed);
- HTTP level: the router (mounted here, as in the mount snippet — it
  is NOT yet mounted in ``backend/main.py``) serves the permission
  endpoints owner-only, 401 without auth, 403 for a non-owner;
- frontend level: the served /app.js contains the gate functions and
  their call sites in the Camera drawer.

NOT covered here (honest): photo/video CAPTURE itself is still not
built — there is no canvas/MediaRecorder path, and no test pretends
one exists.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from backend.main import _current_owner, _mutating_owner, create_app, get_db
from database.session import reset_engine
from security.camera_gate import CameraPermissionStore, create_camera_gate_router


# ---------------------------------------------------------------------------
# Store-level tests (deny-by-default record)
# ---------------------------------------------------------------------------


def test_no_grant_means_denied(tmp_path):
    store = CameraPermissionStore(tmp_path)
    assert store.is_allowed(1, "photo") is False
    assert store.is_allowed(1, "video") is False
    assert store.grants_for(1) == {"photo": False, "video": False}


def test_grant_then_allowed_then_revoke_denied(tmp_path):
    store = CameraPermissionStore(tmp_path)
    assert store.grant(1, "photo") == {"photo": True, "video": False}
    assert store.is_allowed(1, "photo") is True
    assert store.is_allowed(1, "video") is False  # other kind untouched
    assert store.revoke(1, "photo") == {"photo": False, "video": False}
    assert store.is_allowed(1, "photo") is False


def test_grants_are_per_user(tmp_path):
    store = CameraPermissionStore(tmp_path)
    store.grant(1, "video")
    assert store.is_allowed(2, "video") is False
    assert store.grants_for(2) == {"photo": False, "video": False}


def test_bad_kind_rejected(tmp_path):
    store = CameraPermissionStore(tmp_path)
    with pytest.raises(ValueError):
        store.grant(1, "audio")
    with pytest.raises(ValueError):
        store.revoke(1, "audio")
    assert store.is_allowed(1, "audio") is False


def test_corrupt_store_fails_closed(tmp_path):
    (tmp_path / "camera-permissions.json").write_text("{not json", encoding="utf-8")
    store = CameraPermissionStore(tmp_path)
    assert store.is_allowed(1, "photo") is False
    # Granting still works (rewrites a clean file).
    assert store.grant(1, "photo")["photo"] is True


def test_grants_persist_across_store_instances(tmp_path):
    CameraPermissionStore(tmp_path).grant(7, "video")
    assert CameraPermissionStore(tmp_path).is_allowed(7, "video") is True


# ---------------------------------------------------------------------------
# HTTP-level tests (router mounted on the test app, as in the mount snippet)
# ---------------------------------------------------------------------------


@pytest.fixture()
def gated_client(settings, engine, tmp_path, monkeypatch):
    """TestClient with the camera-gate router mounted (main.py is not
    edited this phase, so the test mounts it exactly as the snippet
    in security/camera_gate.py says to)."""
    monkeypatch.setenv("UNIQUE_AI_WORKSPACE_DIR", str(tmp_path / "workspaces"))
    reset_engine()
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

    def override_get_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app = create_app(settings)
    app.dependency_overrides[get_db] = override_get_db
    app.include_router(
        create_camera_gate_router(
            CameraPermissionStore(tmp_path / "camera-gate"),
            _current_owner,
            _mutating_owner,
        )
    )
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    reset_engine()


def _register_and_login(client, username="owner", password="OwnerPass1"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


def test_camera_permission_requires_auth(gated_client):
    assert gated_client.get("/api/v1/camera/permission").status_code == 401
    assert gated_client.post(
        "/api/v1/camera/permission/grant", json={"kind": "photo"}
    ).status_code == 401


def test_camera_permission_requires_owner(gated_client):
    _owner_headers(gated_client)  # first registered user is the owner
    guest = _register_and_login(gated_client, "guest", "Password123")
    assert gated_client.get("/api/v1/camera/permission", headers=guest).status_code == 403
    assert gated_client.post(
        "/api/v1/camera/permission/grant", json={"kind": "photo"}, headers=guest
    ).status_code == 403


def test_camera_permission_grant_check_revoke_flow(gated_client):
    headers = _owner_headers(gated_client)
    base = "/api/v1/camera/permission"
    # Deny by default.
    assert gated_client.get(base, headers=headers).json() == {
        "photo": False,
        "video": False,
    }
    assert gated_client.get(f"{base}/check", params={"kind": "photo"}, headers=headers).json() == {
        "kind": "photo",
        "allowed": False,
    }
    # Explicit grant -> allowed.
    granted = gated_client.post(f"{base}/grant", json={"kind": "photo"}, headers=headers)
    assert granted.status_code == 200
    assert granted.json() == {"photo": True, "video": False}
    assert gated_client.get(f"{base}/check", params={"kind": "photo"}, headers=headers).json()["allowed"] is True
    assert gated_client.get(f"{base}/check", params={"kind": "video"}, headers=headers).json()["allowed"] is False
    # Revoke -> denied again.
    revoked = gated_client.post(f"{base}/revoke", json={"kind": "photo"}, headers=headers)
    assert revoked.status_code == 200
    assert revoked.json() == {"photo": False, "video": False}
    assert gated_client.get(f"{base}/check", params={"kind": "photo"}, headers=headers).json()["allowed"] is False


def test_camera_permission_bad_kind_is_400(gated_client):
    headers = _owner_headers(gated_client)
    base = "/api/v1/camera/permission"
    assert gated_client.post(f"{base}/grant", json={"kind": "audio"}, headers=headers).status_code == 400
    assert gated_client.post(f"{base}/revoke", json={"kind": "audio"}, headers=headers).status_code == 400
    assert gated_client.get(f"{base}/check", params={"kind": "audio"}, headers=headers).status_code == 400


# ---------------------------------------------------------------------------
# Frontend-level static checks (served /app.js)
# ---------------------------------------------------------------------------


def test_frontend_contains_camera_gate(client):
    js = client.get("/app.js")
    assert js.status_code == 200
    text = js.text
    # Gate functions (frontend side of security/camera_gate.py).
    for name in (
        "requestCameraSavePermission",
        "revokeCameraSavePermission",
        "checkCameraSavePermission",
        "requireCameraSavePermission",
        "cameraSaveAttempt",
    ):
        assert name in text, f"{name} missing from served app.js"
    # The gate is wired to the backend endpoints.
    assert "/api/v1/camera/permission/grant" in text
    assert "/api/v1/camera/permission/revoke" in text
    assert "/api/v1/camera/permission/check" in text
    # Gate call sites in the Camera drawer: grant/revoke buttons and
    # the save choke-point buttons.
    for element_id in (
        "cameraGrantPhotoBtn",
        "cameraGrantVideoBtn",
        "cameraRevokePhotoBtn",
        "cameraRevokeVideoBtn",
        "cameraSavePhotoBtn",
        "cameraSaveVideoBtn",
        "cameraGateStatus",
    ):
        assert element_id in text, f"{element_id} missing from served app.js"
    # Honest: the gate is built, capture itself is still not built.
    assert "capture itself is not built yet" in text
