"""Side Browser file-operations proof (Master Plan 2 v3, Phase 13, §14).

Re-audit List 2 item 32: upload/attach paths existed at the agent
workspace level (Phase 6) but there was no separate Side Browser
file-operation proof — the Side Browser's own USER workspace had no
upload endpoint at all (``/api/v1/agents/USER/workspace/upload``
404s: ``USER`` is not one of the seven agents), and no test ever put
a file into the USER workspace uploads dir.

Phase 13 adds that surface in ``backend/side_browser_files.py``
(reusing the Phase 6 machinery in ``browser/manager.py`` against the
dedicated USER workspace) and proves it here with the FastAPI
TestClient:

- upload a file through the side-browser endpoint -> it lands in the
  USER workspace ``uploads/`` dir on disk with the exact bytes, and
  the manager records it;
- negative: disallowed extension (.exe / .sh) rejected 400;
- negative: oversize file (> 10 MB) rejected 400;
- negative: path-traversal filename rejected 400;
- attach of a never-uploaded file rejected 400; attach of an uploaded
  file with no live browser page fails honestly (502, never a faked
  success);
- 401 without auth, 403 for a non-owner.

The router is mounted here, as in the mount snippet — it is NOT yet
mounted in ``backend/main.py`` (that file is owned by another package
this phase). A live-browser attach (real ``<input type=file>`` on a
real page) is still outstanding and is NOT claimed here.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from backend.main import _current_owner, _mutating_owner, create_app, get_db
from backend.side_browser_files import create_side_browser_files_router
from database.session import reset_engine


@pytest.fixture(autouse=True)
def _workspace_dir_in_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("UNIQUE_AI_WORKSPACE_DIR", str(tmp_path / "workspaces"))


@pytest.fixture()
def sb_client(settings, engine, tmp_path):
    """TestClient with the side-browser files router mounted (main.py
    is not edited this phase, so the test mounts it exactly as the
    snippet in backend/side_browser_files.py says to)."""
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
        create_side_browser_files_router(get_db, _current_owner, _mutating_owner)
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


def _user_uploads_dir(sb_client):
    manager = sb_client.app.state.workspace_manager
    return manager.base_dir / "USER" / "uploads"


def test_agent_upload_route_404s_for_user_workspace(sb_client):
    """Why the new endpoint exists: the Phase 6 agent route refuses
    USER (not one of the seven agents)."""
    headers = _owner_headers(sb_client)
    res = sb_client.post(
        "/api/v1/agents/USER/workspace/upload",
        files={"file": ("note.txt", b"hello", "text/plain")},
        headers=headers,
    )
    assert res.status_code == 404


def test_side_browser_upload_lands_in_user_uploads_dir(sb_client):
    headers = _owner_headers(sb_client)
    payload = b"Side Browser upload proof.\n"
    res = sb_client.post(
        "/api/v1/side-browser/upload",
        files={"file": ("note.txt", payload, "text/plain")},
        headers=headers,
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["workspace"] == "USER"
    assert data["filename"] == "note.txt"
    assert data["size_bytes"] == len(payload)
    # Real file on disk, exact bytes, in the USER workspace uploads dir.
    stored = _user_uploads_dir(sb_client) / "note.txt"
    assert stored.is_file()
    assert stored.read_bytes() == payload
    # The manager recorded the upload (visible to attach + status).
    manager = sb_client.app.state.workspace_manager
    assert "note.txt" in manager.status("USER")["uploads"]


def test_side_browser_upload_requires_auth(sb_client):
    res = sb_client.post(
        "/api/v1/side-browser/upload",
        files={"file": ("note.txt", b"hello", "text/plain")},
    )
    assert res.status_code == 401


def test_side_browser_upload_requires_owner(sb_client):
    _owner_headers(sb_client)  # first registered user is the owner
    guest = _register_and_login(sb_client, "guest", "Password123")
    res = sb_client.post(
        "/api/v1/side-browser/upload",
        files={"file": ("note.txt", b"hello", "text/plain")},
        headers=guest,
    )
    assert res.status_code == 403


def test_side_browser_upload_rejects_disallowed_extension(sb_client):
    headers = _owner_headers(sb_client)
    for name in ("tool.exe", "run.sh", "setup.msi", "evil.py"):
        res = sb_client.post(
            "/api/v1/side-browser/upload",
            files={"file": (name, b"#!/bin/sh\necho hi", "application/octet-stream")},
            headers=headers,
        )
        assert res.status_code == 400, f"{name} was not rejected: {res.status_code}"
        assert not (_user_uploads_dir(sb_client) / name).exists()


def test_side_browser_upload_rejects_oversize_file(sb_client):
    headers = _owner_headers(sb_client)
    big = b"x" * (10 * 1024 * 1024 + 1)  # 10 MB + 1 byte
    res = sb_client.post(
        "/api/v1/side-browser/upload",
        files={"file": ("big.txt", big, "text/plain")},
        headers=headers,
    )
    assert res.status_code == 400
    assert "too large" in res.json()["detail"].lower()
    assert not (_user_uploads_dir(sb_client) / "big.txt").exists()


def test_side_browser_upload_rejects_path_traversal(sb_client):
    headers = _owner_headers(sb_client)
    res = sb_client.post(
        "/api/v1/side-browser/upload",
        files={"file": ("../evil.txt", b"hi", "text/plain")},
        headers=headers,
    )
    assert res.status_code == 400


def test_side_browser_attach_rejects_never_uploaded_file(sb_client):
    headers = _owner_headers(sb_client)
    res = sb_client.post(
        "/api/v1/side-browser/attach",
        json={"selector": "input[type=file]", "filename": "missing.txt"},
        headers=headers,
    )
    assert res.status_code == 400
    assert "upload it first" in res.json()["detail"]


def test_side_browser_attach_without_live_page_fails_honestly(sb_client):
    """Upload succeeds, but attach needs a live browser page in the
    USER workspace — there is none in this TestClient run, so the
    attach must fail honestly (502), never report a fake success."""
    headers = _owner_headers(sb_client)
    up = sb_client.post(
        "/api/v1/side-browser/upload",
        files={"file": ("form.txt", b"attach me", "text/plain")},
        headers=headers,
    )
    assert up.status_code == 200
    res = sb_client.post(
        "/api/v1/side-browser/attach",
        json={"selector": "input[type=file]", "filename": "form.txt"},
        headers=headers,
    )
    assert res.status_code == 502, res.text
    assert res.status_code != 200  # never a faked success
