"""Master Plan 2 v3, Phase 3 (web app + PWA + dashboard, Chromebook-first).

Covers what Phase 3 built, on top of the Phase 2 /api/v1 surface:
- PWA foundation: manifest + icons + service worker served with the
  right content types (T-37 Chromebook PWA, in part — the real
  Chromebook install is a Phase 11 live test, not claimed here).
- Dashboard screens wired to real endpoints: home/cloud summary,
  Cloud Status, Sync (conflict resolve + restore of the losing
  version + queue drain), Sessions & Devices (revoke), Account
  (two-step deletion) (T-2, T-23, T-24, T-25, T-27).
- Offline indicator + queued-work count in the client code.
- Client-secrets scan clean on ALL frontend files incl. the new
  ones, with a planted-key positive control (T-27, T-10).
- Master Lock 423 still applies to v1 mutations (T-10, T-14).

No old test file is modified. The UI flows are exercised through
the same API the UI calls (the browser itself is not driven here);
the live-browser PWA check (install, offline cache) is a separate
Playwright run against a running server — see documentation/web-pwa.md.
"""

from __future__ import annotations

import json
import os
import re

import pytest

from scripts.scan_client_secrets import DEFAULT_FILES, scan_files

PASSWORD = "Pass1234"

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(REPO, "frontend")


def _register(client, username="owner1", password=PASSWORD):
    resp = client.post(
        "/api/auth/register",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _login(client, username="owner1", password=PASSWORD, device_id=None, device_name=None):
    body = {"username": username, "password": password}
    if device_id:
        body["device_id"] = device_id
    if device_name:
        body["device_name"] = device_name
    resp = client.post("/api/auth/login", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


def _auth(client, username="owner1", **login_kwargs):
    _register(client, username)
    return {"Authorization": f"Bearer {_login(client, username, **login_kwargs)}"}


def _read(relpath):
    with open(os.path.join(FRONTEND, relpath), encoding="utf-8") as handle:
        return handle.read()


# ---------------------------------------------------------------------------
# 1. PWA foundation (T-37, in part)
# ---------------------------------------------------------------------------


def test_manifest_served_with_correct_content_type_and_fields(client):
    resp = client.get("/manifest.webmanifest")
    assert resp.status_code == 200, resp.text
    assert "application/manifest+json" in resp.headers["content-type"]
    manifest = resp.json()
    assert manifest["name"] == "UNIQUE AI"
    assert manifest["short_name"] == "UNIQUE AI"
    assert manifest["start_url"] == "/"
    assert manifest["display"] == "standalone"
    assert manifest["theme_color"] == "#0a1128"
    assert manifest["background_color"] == "#0a1128"
    icons = {entry["sizes"]: entry for entry in manifest["icons"]}
    assert {"192x192", "512x512"} <= set(icons)
    assert all(entry["type"] == "image/png" for entry in icons.values())
    # The file on disk is the same document the server serves.
    assert json.loads(_read("manifest.webmanifest")) == manifest


def test_manifest_icons_exist_and_are_served_as_real_pngs(client):
    for size in (192, 512):
        resp = client.get(f"/icons/icon-{size}.png")
        assert resp.status_code == 200, resp.text
        assert "image/png" in resp.headers["content-type"]
        assert resp.content[:8] == b"\x89PNG\r\n\x1a\n", "not a real PNG"
        assert len(resp.content) > 1000, "icon suspiciously small"
        # Served bytes are the file on disk, not a placeholder.
        with open(os.path.join(FRONTEND, "icons", f"icon-{size}.png"), "rb") as handle:
            assert handle.read() == resp.content


def test_service_worker_served_from_root_with_versioned_cache(client):
    resp = client.get("/sw.js")
    assert resp.status_code == 200, resp.text
    assert "javascript" in resp.headers["content-type"]
    body = resp.text
    # Versioned cache name so old shells are dropped on activation.
    assert re.search(r'CACHE_VERSION\s*=\s*"unique-ai-shell-v\d+"', body)
    assert "unique-ai-shell-v1" in body
    # Cache-first app shell: every file the dashboard needs offline.
    for asset in ("/", "/app.js", "/styles.css", "/manifest.webmanifest",
                  "/vendor/maplibre-gl.js", "/vendor/maplibre-gl.css"):
        assert f'"{asset}"' in body, f"app shell missing {asset}"
    # Network-first for /api/* with an HONEST offline fallback
    # (a 503 JSON error, never a fake success).
    assert "/api/" in body
    assert "503" in body
    assert "Offline" in body
    assert "skipWaiting" in body and "clients.claim" in body
    # No secret material in the worker.
    assert "api_key" not in body.lower()
    assert "GEMINI_API_KEY" not in body


def test_app_registers_service_worker_and_tracks_offline_state(client):
    js = _read("app.js")
    # Registration call (root scope — sw.js served from /).
    assert 'navigator.serviceWorker.register("/sw.js")' in js
    # Offline indicator: browser state + API reachability + queue count.
    assert "updateOfflinePill" in js
    assert 'window.addEventListener("online"' in js
    assert 'window.addEventListener("offline"' in js
    assert "navigator.onLine" in js
    assert "/api/v1/sync/queue" in js
    # The offline pill lists what is unavailable offline (v3 §13/§18).
    assert "OFFLINE_UNAVAILABLE" in js
    assert "Gemini cloud AI" in js
    assert "Cloud sync and backup" in js


def test_dashboard_index_links_manifest_and_has_phase3_nav(client):
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.text
    assert 'rel="manifest" href="/manifest.webmanifest"' in body
    assert 'name="theme-color" content="#0a1128"' in body
    # Offline pill + the four new top-bar screens.
    assert 'id="offlinePill"' in body
    assert 'id="cloudBtn"' in body
    assert 'id="syncBtn"' in body
    assert 'id="sessionsBtn"' in body
    assert 'id="accountBtn"' in body
    # Home screen shows the cloud summary block.
    assert 'id="cloudInfo"' in body
    assert 'id="cloudNote"' in body


def test_dashboard_routes_still_serve(client):
    js = client.get("/app.js")
    assert js.status_code == 200
    assert "javascript" in js.headers["content-type"]
    assert "/api/v1/status" in js.text
    assert "/api/v1/cloud/status" in js.text
    assert "/api/v1/sync/changes" in js.text
    assert "/api/v1/sessions" in js.text
    assert "/api/v1/account/delete/status" in js.text
    css = client.get("/styles.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    # Unknown /api paths still 404 (no StaticFiles mount).
    assert client.get("/api/no-such-endpoint").status_code == 404


# ---------------------------------------------------------------------------
# 2. Home + Cloud Status screens (T-27, T-25)
# ---------------------------------------------------------------------------


def test_api_v1_status_shape_used_by_home_screen(client):
    headers = _auth(client)
    resp = client.get("/api/v1/status", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["api_version"] == "1"
    assert data["app_version"] == "0.9.0"
    assert data["database"]["backend"] == "sqlite"
    assert data["schema_version"] == 5  # Phase 13: schema v5 (task_notifications)
    assert data["locked"] is False
    cloud = data["cloud"]
    # The cloud summary the home screen renders.
    assert cloud["true_24_7"] is False
    assert cloud["free_servers_sleep"] is True
    assert cloud["total_providers"] == 6
    assert cloud["configured_count"] == 0  # no credentials in tests


def test_cloud_status_honesty_true_24_7_is_false(client):
    """T-25/T-27: the payload the Cloud screen renders must state
    plainly that there is NO true 24/7 on the free tier."""
    headers = _auth(client)
    data = client.get("/api/v1/cloud/status", headers=headers).json()
    assert data["true_24_7"] is False
    assert data["free_servers_sleep"] is True
    assert "120" in data["sleep_wake_note"]
    assert len(data["providers"]) == 6
    assert {p["name"] for p in data["providers"]} == {
        "cloudflare_pages", "neon_postgres", "cloudflare_r2",
        "gemini_flash_lite", "github", "uptime_robot",
    }
    assert all(p["status"] == "needs-credentials" for p in data["providers"])
    assert all("free_limit" in p for p in data["providers"])
    # The UI renders this honesty verbatim.
    js = _read("app.js")
    assert "no true 24/7" in js.lower() or "No true 24/7" in js
    assert "up to ~120 seconds" in js


def test_cloud_wake_endpoint_used_by_wake_check(client):
    headers = _auth(client)
    # Bad URL: refused, nothing measured.
    assert client.get("/api/v1/cloud/wake?url=ftp://example.com", headers=headers).status_code == 400
    # Dead port: honestly woke=False, never a fake pass.
    dead = client.get("/api/v1/cloud/wake?url=http://127.0.0.1:1", headers=headers)
    assert dead.status_code == 200, dead.text
    body = dead.json()
    assert body["woke"] is False
    assert body["within_threshold"] is False
    assert body["sleep_behaviour"]["free_servers_sleep"] is True
    assert body["sleep_behaviour"]["true_24_7_on_free"] is False
    # Non-owner may not measure wakes.
    _register(client, "guest2", "Password123")
    guest = {"Authorization": f"Bearer {_login(client, 'guest2', 'Password123')}"}
    assert client.get("/api/v1/cloud/wake?url=http://127.0.0.1:1", headers=guest).status_code == 403
    # The UI's wake form calls exactly this endpoint.
    assert "/api/v1/cloud/wake?url=" in _read("app.js")


# ---------------------------------------------------------------------------
# 3. Sync screen (T-24, T-27)
# ---------------------------------------------------------------------------


def test_sync_screen_flows_end_to_end(client):
    """The Sync screen's three flows, via the API it calls:
    conflict resolve + restore of the losing version + queue drain."""
    headers = _auth(client)
    # Two writes to one preference: v1 light, v2 dark, loser preserved.
    client.post("/api/v1/sync/push", headers=headers,
                json={"entity_type": "preference", "entity_id": "theme",
                      "operation": "update", "payload": {"key": "theme", "value": "light"}})
    client.post("/api/v1/sync/push", headers=headers,
                json={"entity_type": "preference", "entity_id": "theme",
                      "operation": "update", "payload": {"key": "theme", "value": "dark"}})
    history = client.get("/api/v1/sync/changes?entity_type=preference", headers=headers).json()
    assert [c["version"] for c in history] == [2, 1]
    assert history[0]["loser_payload"] == {"key": "theme", "value": "light"}
    # Restore the losing version: it becomes current afterwards.
    oldest = [c for c in history if c["version"] == 1][0]
    restored = client.post(f"/api/v1/sync/restore/{oldest['id']}", headers=headers)
    assert restored.status_code == 201, restored.text
    assert restored.json()["operation"] == "restore"
    assert restored.json()["payload"] == {"key": "theme", "value": "light"}
    after = client.get("/api/v1/sync/changes?entity_type=preference", headers=headers).json()
    assert after[0]["operation"] == "restore"
    assert after[0]["payload"] == {"key": "theme", "value": "light"}
    assert after[0]["version"] == 3
    # Sensitive conflict: 409, then explicit resolve.
    client.post("/api/v1/sync/push", headers=headers,
                json={"entity_type": "security", "entity_id": "lock",
                      "operation": "update", "payload": {"locked": True}})
    conflict = client.post("/api/v1/sync/push", headers=headers,
                           json={"entity_type": "security", "entity_id": "lock",
                                 "operation": "update", "payload": {"locked": False}})
    assert conflict.status_code == 409
    change_id = client.get("/api/v1/sync/changes?entity_type=security", headers=headers).json()[0]["id"]
    resolved = client.post(f"/api/v1/sync/conflicts/{change_id}/resolve", headers=headers,
                           json={"resolution": "keep_old"})
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"
    # Offline queue: enqueue -> drain shows the drained count.
    queued = client.post("/api/v1/sync/queue", headers=headers,
                         json={"entity_type": "preference", "entity_id": "lang",
                               "operation": "update",
                               "payload": {"key": "lang", "value": "ur"},
                               "origin_device_id": "dev-offline"})
    assert queued.status_code == 201
    drained = client.post("/api/v1/sync/queue/drain", headers=headers)
    assert drained.status_code == 200
    assert drained.json()["applied"] == 1
    assert drained.json()["conflicted"] == 0
    rows = client.get("/api/v1/sync/queue", headers=headers).json()
    assert rows[0]["status"] == "applied"
    # The UI calls exactly these endpoints.
    js = _read("app.js")
    for endpoint in ("/api/v1/sync/changes", "/api/v1/sync/conflicts/",
                     "/api/v1/sync/restore/", "/api/v1/sync/queue/drain"):
        assert endpoint in js


def test_offline_queue_enqueue_then_drain_no_loss(client):
    """T-27: queued work resumes on reconnect with no data loss."""
    headers = _auth(client)
    for entity_id, value in (("theme", "dark"), ("lang", "ur")):
        resp = client.post("/api/v1/sync/queue", headers=headers,
                           json={"entity_type": "preference", "entity_id": entity_id,
                                 "operation": "update",
                                 "payload": {"key": entity_id, "value": value}})
        assert resp.status_code == 201, resp.text
    pending = [r for r in client.get("/api/v1/sync/queue", headers=headers).json()
               if r["status"] == "pending"]
    assert len(pending) == 2
    drained = client.post("/api/v1/sync/queue/drain", headers=headers).json()
    assert drained == {"applied": 2, "conflicted": 0, "failed": 0}
    assert client.post("/api/v1/sync/queue/drain", headers=headers).json()["applied"] == 0


# ---------------------------------------------------------------------------
# 4. Sessions & Devices screen (T-2)
# ---------------------------------------------------------------------------


def test_sessions_devices_screen_lists_and_revokes(client):
    _register(client, "deviceowner")
    token_a = _login(client, "deviceowner", device_id="dev-chromebook", device_name="Chromebook")
    token_b = _login(client, "deviceowner", device_id="dev-phone", device_name="Phone")
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}
    devices = client.get("/api/v1/devices", headers=headers_a).json()
    assert {d["device_id"] for d in devices} == {"dev-chromebook", "dev-phone"}
    sessions = client.get("/api/v1/sessions", headers=headers_a).json()
    assert len(sessions) == 2
    assert all("token_hash" not in s for s in sessions)
    # Revoke the whole phone: its token dies, the Chromebook works.
    revoked = client.delete("/api/v1/devices/dev-phone", headers=headers_a)
    assert revoked.status_code == 200
    assert revoked.json()["sessions_revoked"] == 1
    assert client.get("/api/v1/status", headers=headers_b).status_code == 401
    assert client.get("/api/v1/status", headers=headers_a).status_code == 200
    # Revoke one session by id — including the CURRENT one: the
    # caller is logged out (the honest behaviour the UI shows).
    live = [s for s in client.get("/api/v1/sessions", headers=headers_a).json() if s["active"]]
    assert len(live) == 1
    assert client.delete(f"/api/v1/sessions/{live[0]['id']}", headers=headers_a).json() == {"revoked": True}
    assert client.get("/api/v1/status", headers=headers_a).status_code == 401
    # The UI calls exactly these endpoints.
    js = _read("app.js")
    assert "/api/v1/sessions/" in js
    assert "/api/v1/devices/" in js


# ---------------------------------------------------------------------------
# 5. Account screen — two-step deletion (T-23)
# ---------------------------------------------------------------------------


def test_account_screen_two_step_deletion_flow(client):
    headers = _auth(client)
    assert client.post("/api/memory", headers=headers,
                       json={"content": "remember this", "kind": "note"}).status_code == 201
    assert client.get("/api/v1/account/delete/status", headers=headers).json() == {"pending": None}
    # Wrong password at step 1: 401, nothing deleted.
    assert client.post("/api/v1/account/delete/request", headers=headers,
                       json={"password": "Wrong1234"}).status_code == 401
    assert client.get("/api/v1/account/delete/status", headers=headers).json() == {"pending": None}
    # Step 1 with the right password.
    req = client.post("/api/v1/account/delete/request", headers=headers,
                      json={"password": PASSWORD, "reason": "leaving"})
    assert req.status_code == 201, req.text
    assert req.json()["status"] == "requested"
    # Wrong password at step 2: 401, nothing deleted.
    assert client.post("/api/v1/account/delete/confirm", headers=headers,
                       json={"password": "Wrong1234", "confirm": True}).status_code == 401
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    # Confirm without the explicit checkbox: refused.
    assert client.post("/api/v1/account/delete/confirm", headers=headers,
                       json={"password": PASSWORD, "confirm": False}).status_code == 400
    # Step 2, properly: account + personal data gone, sessions gone.
    done = client.post("/api/v1/account/delete/confirm", headers=headers,
                       json={"password": PASSWORD, "confirm": True})
    assert done.status_code == 200, done.text
    assert done.json()["deleted"]["users"] == 1
    assert client.get("/api/v1/status", headers=headers).status_code == 401
    assert client.post("/api/auth/login",
                       json={"username": "owner1", "password": PASSWORD}).status_code == 401
    # The UI calls exactly these endpoints, with re-auth at both steps.
    js = _read("app.js")
    assert "/api/v1/account/delete/request" in js
    assert "/api/v1/account/delete/confirm" in js
    assert "/api/v1/account/delete/cancel" in js
    assert "noAuthRedirect: true" in js  # 401 = wrong password, not a dead session


def test_account_screen_cancel_clears_pending(client):
    headers = _auth(client)
    assert client.post("/api/v1/account/delete/request", headers=headers,
                       json={"password": PASSWORD}).status_code == 201
    assert client.get("/api/v1/account/delete/status", headers=headers).json()["pending"] is not None
    assert client.post("/api/v1/account/delete/cancel", headers=headers).json() == {"cancelled": True}
    assert client.get("/api/v1/account/delete/status", headers=headers).json() == {"pending": None}
    # The account still works after cancelling.
    assert client.get("/api/v1/account/delete/status", headers=headers).status_code == 200
    assert client.get("/api/auth/me", headers=headers).status_code == 200


# ---------------------------------------------------------------------------
# 6. Client secrets + Master Lock (T-27, T-10, T-14)
# ---------------------------------------------------------------------------


def test_client_secrets_scan_clean_on_all_frontend_files(tmp_path):
    # Every client file the browser loads, including the Phase 3 ones.
    files = (
        os.path.join(FRONTEND, "app.js"),
        os.path.join(FRONTEND, "index.html"),
        os.path.join(FRONTEND, "styles.css"),
        os.path.join(FRONTEND, "manifest.webmanifest"),
        os.path.join(FRONTEND, "sw.js"),
    )
    for path in files:
        assert os.path.exists(path), f"missing client file {path}"
    assert scan_files(files) == []
    # The no-arg default scan covers the same set.
    assert scan_files() == []
    assert set(DEFAULT_FILES) == set(files)


def test_client_secrets_scan_positive_control_and_directory_guard(tmp_path):
    # A planted key IS caught (the scan is not a rubber stamp).
    planted = tmp_path / "planted.js"
    planted.write_text('const key = "sk-abcdefghijklmnopqrst";\n', encoding="utf-8")
    findings = scan_files((str(planted),))
    assert len(findings) == 1
    assert findings[0]["pattern"] == "OpenAI-style key"
    # The Phase 2 wart, fixed in Phase 3: a directory argument no
    # longer crashes with IsADirectoryError — it is skipped.
    assert scan_files((str(tmp_path),)) == []


def test_master_lock_423_still_applies_to_v1_mutations(client):
    """T-10/T-14: while the Master Lock is on, v1 mutations refuse
    with 423; reads still work; unlock restores mutations."""
    headers = _auth(client)
    assert client.post("/api/security/emergency-stop", headers=headers,
                       json={"confirm": True}).status_code == 200
    resp = client.post("/api/v1/sync/push", headers=headers,
                       json={"entity_type": "preference", "entity_id": "theme",
                             "operation": "update", "payload": {"key": "theme", "value": "dark"}})
    assert resp.status_code == 423, resp.text
    assert client.get("/api/v1/status", headers=headers).status_code == 200
    assert client.post("/api/security/unlock", headers=headers,
                       json={"confirm": True}).status_code == 200
    assert client.post("/api/v1/sync/push", headers=headers,
                       json={"entity_type": "preference", "entity_id": "theme",
                             "operation": "update", "payload": {"key": "theme", "value": "dark"}}).status_code == 201


def test_honest_later_phase_notes_present_in_client(client):
    """Screens whose real backend belongs to a later phase must say
    so plainly, never show a fake working control."""
    js = _read("app.js")
    assert "comes in Phase 5" in js  # agent controller
    assert "comes in Phase 7" in js  # wake word + alarm
    assert "comes in Phase 8" in js  # studios + Study Studio
    assert "comes in Phase 9" in js or "Phase 9" in js  # integrations / API-key store
    assert "Hey Unique" in js
