"""Master Plan 2 v3, Phase 2 (cloud base) tests.

Covers the Phase 2 scope only: provider-independent DB layer
(SQLite + PostgreSQL), versioned migrations, sync + conflict rules,
per-device sessions, two-step account deletion, the versioned
``/api/v1`` surface, free-infrastructure honesty, the client
secrets scan (T-27), the wake measurement (T-25, local part), and
backup/restore (T-38).

No old test is modified. The full old suite (362 tests) must still
pass alongside these.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.settings import Settings
from database.migrations import SCHEMA_VERSION, apply_migrations, get_schema_version
from database.models import (
    AccountDeletionRequest,
    AuditLog,
    Base,
    Memory,
    SyncChange,
    User,
)
from database.providers import (
    build_engine,
    check_postgres_ready,
    compile_postgres_ddl,
    describe_database,
    detect_backend,
    postgres_driver_available,
    redact_url,
)
from database.sync import (
    SyncConflict,
    SyncError,
    drain_queue,
    enqueue_offline,
    list_history,
    push_change,
    record_change,
    resolve_conflict,
    restore_version,
)
from cloud.providers import free_tier_summary, provider_statuses
from cloud.wake import WAKE_TIMEOUT_SECONDS, measure_wake
from scripts.scan_client_secrets import scan_files


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PASSWORD = "Pass1234"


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


# ---------------------------------------------------------------------------
# 1. Provider-independent DB layer
# ---------------------------------------------------------------------------


def test_detect_backend_and_redaction():
    assert detect_backend("sqlite:///./database/unique_ai.db") == "sqlite"
    assert detect_backend("postgresql://u:p@host:5432/db") == "postgresql"
    assert detect_backend("postgresql+psycopg2://u:p@host/db") == "postgresql"
    with pytest.raises(ValueError):
        detect_backend("mysql://u:p@host/db")
    redacted = redact_url("postgresql://owner:s3cret-pass@neon.host:5432/unique_ai")
    assert "s3cret-pass" not in redacted
    assert "***" in redacted
    assert "neon.host" in redacted


def test_postgres_driver_installed_and_ready():
    ok, name = postgres_driver_available()
    assert ok and name in ("psycopg2", "psycopg")
    # A Postgres URL with the driver present passes the readiness check.
    check_postgres_ready("postgresql://u:p@localhost:5432/unique_ai")


def test_postgres_engine_builds_without_connecting():
    """build_engine for Postgres constructs (lazy — no connection is
    attempted, so no live server is needed for this check)."""
    settings = Settings(database_url="postgresql://u:p@localhost:5432/unique_ai")
    engine = build_engine(settings)
    assert engine.dialect.name == "postgresql"
    assert engine.dialect.driver == "psycopg2"
    engine.dispose()


def test_postgres_ddl_compiles_for_all_tables():
    """Every table's CREATE TABLE compiles for the PostgreSQL dialect
    — the Postgres schema check that is possible without a live
    server. A SQLite-only construct would fail or mistranslate here."""
    ddl = compile_postgres_ddl()
    # Phase 13 (re-audit item 74 / P1-9d): the failed-task notifications
    # table is the 19th — the pin moves 18 -> 19 deliberately, with
    # the new table named in the required list below. If this count
    # moves again, a schema change happened: check migrations.py.
    assert len(ddl) == 19
    for required in (
        "users",
        "sessions",
        "memories",
        "sync_changes",
        "sync_queue",
        "account_deletion_requests",
        "api_keys",
        "background_jobs",
        "background_job_events",
        "task_notifications",
    ):
        assert required in ddl
    # Per-device columns made it into the Postgres DDL.
    assert "device_id" in ddl["sessions"]
    assert "device_name" in ddl["sessions"]
    assert "last_seen_at" in ddl["sessions"]
    # Postgres uses sequences, not SQLite autoincrement keywords.
    assert "SERIAL" in ddl["sync_changes"]
    # Phase 9 (v3): the per-person encrypted API-key store — one row
    # per (owner, provider), enforced by the unique constraint.
    assert "SERIAL" in ddl["api_keys"]
    assert "uq_api_keys_user_provider" in ddl["api_keys"]


def test_describe_database_never_leaks_password():
    desc = describe_database(
        Settings(database_url="postgresql://u:topsecret@host:5432/db")
    )
    assert desc["backend"] == "postgresql"
    assert desc["cloud"] is True
    assert "topsecret" not in json.dumps(desc)


# ---------------------------------------------------------------------------
# 2. Versioned migrations
# ---------------------------------------------------------------------------


def test_migrations_idempotent_and_versioned(tmp_path):
    path = tmp_path / "mig.db"
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    # Phase 13: schema v5 — the task_notifications table (failed-task
    # user notification, re-audit item 74) is the 19th table / v5.
    assert apply_migrations(engine) == SCHEMA_VERSION == 5
    assert apply_migrations(engine) == 5  # second run changes nothing
    assert get_schema_version(engine) == 5
    tables = inspect(engine).get_table_names()
    for required in ("schema_migrations", "sync_changes", "sync_queue", "account_deletion_requests",
                       "background_jobs", "background_job_events"):
        assert required in tables
    engine.dispose()


def test_migrations_upgrade_legacy_sessions_table(tmp_path):
    """A pre-Phase-2 database (sessions table WITHOUT the device
    columns) gains them from the migration — the upgrade path for an
    existing install."""
    path = tmp_path / "legacy.db"
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE sessions (id INTEGER PRIMARY KEY, "
                "user_id INTEGER NOT NULL, token_hash VARCHAR(64) NOT NULL, "
                "expires_at TIMESTAMP NOT NULL, created_at TIMESTAMP NOT NULL)"
            )
        )
    assert apply_migrations(engine) == 5  # Phase 13: schema v5
    columns = {c["name"] for c in inspect(engine).get_columns("sessions")}
    assert {"device_id", "device_name", "last_seen_at"} <= columns
    engine.dispose()


def test_init_db_runs_migrations(tmp_path):
    from database.session import init_db, reset_engine

    reset_engine()
    try:
        settings = Settings(database_url=f"sqlite:///{tmp_path / 'init.db'}")
        init_db(settings)
        from database.session import get_engine

        assert get_schema_version(get_engine(settings)) == 5  # Phase 13: schema v5
    finally:
        reset_engine()


# ---------------------------------------------------------------------------
# 3. Sync + conflict rules (T-24 / T-27)
# ---------------------------------------------------------------------------


def test_sync_last_write_wins_and_loser_preserved(db_session):
    from security.auth import register_user

    user = register_user(db_session, "syncowner", PASSWORD)
    push_change(db_session, user.id, "preference", "theme", "update",
                {"key": "theme", "value": "light"})
    second = push_change(db_session, user.id, "preference", "theme", "update",
                         {"key": "theme", "value": "dark"})
    assert second.version == 2
    assert json.loads(second.loser_payload) == {"key": "theme", "value": "light"}
    history = list_history(db_session, user.id, entity_type="preference")
    assert [row.version for row in history] == [2, 1]
    assert all(row.status == "applied" for row in history)


def test_sync_sensitive_conflict_needs_explicit_resolution(db_session):
    from security.auth import register_user

    user = register_user(db_session, "syncowner2", PASSWORD)
    record_change(db_session, user.id, "security", "lock", "update", {"locked": True})
    # A differing write to a sensitive entity: recorded as conflicted,
    # nothing applied, and the caller gets the conflict.
    with pytest.raises(SyncConflict) as excinfo:
        record_change(db_session, user.id, "security", "lock", "update", {"locked": False})
    change = excinfo.value.change
    assert change.status == "conflicted"
    assert json.loads(change.loser_payload) == {"locked": True}
    # Resolving explicitly works — and the losing payload stays in history.
    resolved = resolve_conflict(db_session, user.id, change.id, "keep_old")
    assert resolved.status == "resolved"
    history = list_history(db_session, user.id, entity_type="security")
    assert any(row.status == "resolved" for row in history)
    assert any(row.loser_payload for row in history)


def test_sync_restore_superseded_version(db_session):
    from security.auth import register_user

    user = register_user(db_session, "syncowner3", PASSWORD)
    first = push_change(db_session, user.id, "preference", "theme", "update",
                        {"key": "theme", "value": "light"})
    push_change(db_session, user.id, "preference", "theme", "update",
                {"key": "theme", "value": "dark"})
    restored = restore_version(db_session, user.id, first.id)
    assert restored.operation == "restore"
    assert json.loads(restored.payload) == {"key": "theme", "value": "light"}
    from database.models import Preference

    row = db_session.query(Preference).filter(
        Preference.user_id == user.id, Preference.key == "theme"
    ).first()
    assert row.value == "light"


def test_sync_delete_only_for_preferences(db_session):
    from security.auth import register_user

    user = register_user(db_session, "syncowner4", PASSWORD)
    with pytest.raises(SyncError):
        push_change(db_session, user.id, "memory", "m1", "delete", {"content": "x"})
    with pytest.raises(SyncError):
        push_change(db_session, user.id, "unknown_thing", "x1", "update", {})


def test_sync_offline_queue_drains_on_reconnect(db_session):
    from security.auth import register_user

    user = register_user(db_session, "syncowner5", PASSWORD)
    enqueue_offline(db_session, user.id, "preference", "theme", "update",
                    {"key": "theme", "value": "dark"}, device_id="dev-offline")
    enqueue_offline(db_session, user.id, "preference", "lang", "update",
                    {"key": "lang", "value": "ur"}, device_id="dev-offline")
    result = drain_queue(db_session, user.id)
    assert result == {"applied": 2, "conflicted": 0, "failed": 0}
    assert drain_queue(db_session, user.id)["applied"] == 0  # queue is empty now
    from database.models import Preference

    values = {
        row.key: row.value
        for row in db_session.query(Preference).filter(Preference.user_id == user.id).all()
    }
    assert values == {"theme": "dark", "lang": "ur"}


def test_sync_queue_conflicted_row_is_never_dropped(db_session):
    from security.auth import register_user

    user = register_user(db_session, "syncowner6", PASSWORD)
    record_change(db_session, user.id, "security", "lock", "update", {"locked": True})
    enqueue_offline(db_session, user.id, "security", "lock", "update",
                    {"locked": False}, device_id="dev-offline")
    result = drain_queue(db_session, user.id)
    assert result["conflicted"] == 1
    from database.models import SyncQueue

    row = db_session.query(SyncQueue).filter(SyncQueue.user_id == user.id).first()
    assert row.status == "conflicted"
    assert row.error  # the reason is recorded, the payload stays readable
    assert json.loads(row.payload) == {"locked": False}


# ---------------------------------------------------------------------------
# 4. Versioned API surface (/api/v1) + old routes still work
# ---------------------------------------------------------------------------


def test_api_v1_status(client):
    headers = _auth(client)
    resp = client.get("/api/v1/status", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["api_version"] == "1"
    assert body["app_version"] == "0.9.0"
    assert body["database"]["backend"] == "sqlite"
    assert body["schema_version"] == 5  # Phase 13: schema v5 (task_notifications)
    assert body["cloud"]["true_24_7"] is False
    assert body["cloud"]["free_only"] is True
    assert body["locked"] is False


def test_api_v1_cloud_status_zero_credentials(client):
    headers = _auth(client)
    resp = client.get("/api/v1/cloud/status", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total_providers"] == 6
    assert body["configured_count"] == 0
    assert all(p["status"] == "needs-credentials" for p in body["providers"])
    assert "GEMINI_API_KEY" not in json.dumps(body)  # no credential values, ever
    assert all("free_limit" in p for p in body["providers"])


def test_old_routes_still_work(client):
    headers = _auth(client)
    assert client.get("/health").status_code == 200
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    assert client.get("/api/personas", headers=headers).status_code == 200


def test_api_v1_requires_auth(client):
    assert client.get("/api/v1/status").status_code == 401
    assert client.get("/api/v1/devices").status_code == 401
    assert client.post("/api/v1/sync/push", json={}).status_code == 401


def test_api_v1_sync_push_and_conflict(client):
    headers = _auth(client)
    ok = client.post(
        "/api/v1/sync/push", headers=headers,
        json={"entity_type": "preference", "entity_id": "theme",
              "operation": "update", "payload": {"key": "theme", "value": "dark"}},
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["version"] == 1
    first = client.post(
        "/api/v1/sync/push", headers=headers,
        json={"entity_type": "security", "entity_id": "lock",
              "operation": "update", "payload": {"locked": True}},
    )
    assert first.status_code == 201
    conflict = client.post(
        "/api/v1/sync/push", headers=headers,
        json={"entity_type": "security", "entity_id": "lock",
              "operation": "update", "payload": {"locked": False}},
    )
    assert conflict.status_code == 409, conflict.text
    assert "explicit resolution" in conflict.json()["detail"]
    # Resolve it explicitly, then the history shows the resolution.
    change_id = client.get("/api/v1/sync/changes?entity_type=security", headers=headers).json()[0]["id"]
    resolved = client.post(
        f"/api/v1/sync/conflicts/{change_id}/resolve", headers=headers,
        json={"resolution": "keep_old"},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"


def test_api_v1_sync_push_rejects_bad_input(client):
    headers = _auth(client)
    assert client.post("/api/v1/sync/push", headers=headers,
                       json={"entity_type": "", "entity_id": "x"}).status_code == 400
    assert client.post("/api/v1/sync/push", headers=headers,
                       json={"entity_type": "memory", "entity_id": "m1",
                             "operation": "delete", "payload": {}}).status_code == 400
    assert client.post("/api/v1/sync/push", headers=headers,
                       json={"entity_type": "nope", "entity_id": "x",
                             "operation": "update", "payload": {}}).status_code == 400


def test_api_v1_sync_restore(client):
    headers = _auth(client)
    client.post("/api/v1/sync/push", headers=headers,
                json={"entity_type": "preference", "entity_id": "theme",
                      "operation": "update", "payload": {"key": "theme", "value": "light"}})
    client.post("/api/v1/sync/push", headers=headers,
                json={"entity_type": "preference", "entity_id": "theme",
                      "operation": "update", "payload": {"key": "theme", "value": "dark"}})
    history = client.get("/api/v1/sync/changes?entity_type=preference", headers=headers).json()
    oldest = [c for c in history if c["version"] == 1][0]
    restored = client.post(f"/api/v1/sync/restore/{oldest['id']}", headers=headers)
    assert restored.status_code == 201, restored.text
    assert restored.json()["operation"] == "restore"
    assert restored.json()["payload"] == {"key": "theme", "value": "light"}


def test_api_v1_offline_queue_roundtrip(client):
    headers = _auth(client)
    queued = client.post("/api/v1/sync/queue", headers=headers,
                         json={"entity_type": "preference", "entity_id": "lang",
                               "operation": "update",
                               "payload": {"key": "lang", "value": "ur"},
                               "origin_device_id": "dev-offline"})
    assert queued.status_code == 201, queued.text
    assert queued.json()["status"] == "pending"
    drained = client.post("/api/v1/sync/queue/drain", headers=headers)
    assert drained.status_code == 200
    assert drained.json()["applied"] == 1
    rows = client.get("/api/v1/sync/queue", headers=headers).json()
    assert rows[0]["status"] == "applied"


def test_api_v1_agent_context_refused(client):
    headers = _auth(client)
    agent_headers = dict(headers, **{"X-Agent-Name": "ORION"})
    resp = client.post("/api/v1/sync/push", headers=agent_headers,
                       json={"entity_type": "preference", "entity_id": "theme",
                             "operation": "update", "payload": {"key": "theme", "value": "dark"}})
    assert resp.status_code == 403, resp.text


def test_api_v1_mutation_blocked_while_master_locked(client):
    headers = _auth(client)
    assert client.post("/api/security/emergency-stop", headers=headers,
                       json={"confirm": True}).status_code == 200
    resp = client.post("/api/v1/sync/push", headers=headers,
                       json={"entity_type": "preference", "entity_id": "theme",
                             "operation": "update", "payload": {"key": "theme", "value": "dark"}})
    assert resp.status_code == 423, resp.text
    # Reads still work while locked; unlock restores mutations.
    assert client.get("/api/v1/status", headers=headers).status_code == 200
    assert client.post("/api/security/unlock", headers=headers,
                       json={"confirm": True}).status_code == 200
    assert client.post("/api/v1/sync/push", headers=headers,
                       json={"entity_type": "preference", "entity_id": "theme",
                             "operation": "update", "payload": {"key": "theme", "value": "dark"}}).status_code == 201


# ---------------------------------------------------------------------------
# 5. Per-device sessions (T-2)
# ---------------------------------------------------------------------------


def test_devices_list_and_revoke(client):
    _register(client, "deviceowner")
    token_a = _login(client, "deviceowner", device_id="dev-chromebook", device_name="Chromebook")
    token_b = _login(client, "deviceowner", device_id="dev-phone", device_name="Phone")
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}
    devices = client.get("/api/v1/devices", headers=headers_a).json()
    assert {d["device_id"] for d in devices} == {"dev-chromebook", "dev-phone"}
    assert all(d["active_session_count"] == 1 for d in devices)
    sessions = client.get("/api/v1/sessions", headers=headers_a).json()
    assert len(sessions) == 2
    assert all("token_hash" not in s for s in sessions)  # no token material exposed
    # Revoke the whole phone: its token dies, the Chromebook keeps working.
    revoked = client.delete("/api/v1/devices/dev-phone", headers=headers_a)
    assert revoked.status_code == 200
    assert revoked.json()["sessions_revoked"] == 1
    assert client.get("/api/v1/status", headers=headers_b).status_code == 401
    assert client.get("/api/v1/status", headers=headers_a).status_code == 200
    # Revoke one session by id.
    remaining = client.get("/api/v1/sessions", headers=headers_a).json()
    assert len(remaining) == 2  # the revoked one is still listed, as revoked
    live = [s for s in remaining if s["active"]]
    assert len(live) == 1
    assert client.delete(f"/api/v1/sessions/{live[0]['id']}", headers=headers_a).json() == {"revoked": True}
    assert client.get("/api/v1/status", headers=headers_a).status_code == 401


# ---------------------------------------------------------------------------
# 6. Account deletion, two-step (T-23)
# ---------------------------------------------------------------------------


def test_account_deletion_full_flow(client, db_session):
    headers = _auth(client)
    # Some personal data to delete.
    assert client.post("/api/memory", headers=headers,
                       json={"content": "remember this", "kind": "note"}).status_code == 201
    assert client.get("/api/v1/account/delete/status", headers=headers).json() == {"pending": None}
    # Wrong password: refused, nothing happens.
    assert client.post("/api/v1/account/delete/request", headers=headers,
                       json={"password": "Wrong1234"}).status_code == 401
    # Step 1: request with the right password.
    req = client.post("/api/v1/account/delete/request", headers=headers,
                      json={"password": PASSWORD, "reason": "leaving"})
    assert req.status_code == 201, req.text
    assert req.json()["status"] == "requested"
    # Second request while one is pending: refused.
    assert client.post("/api/v1/account/delete/request", headers=headers,
                       json={"password": PASSWORD}).status_code == 401
    # Step 2 without explicit approval: refused, nothing deleted.
    assert client.post("/api/v1/account/delete/confirm", headers=headers,
                       json={"password": PASSWORD, "confirm": False}).status_code == 400
    # Step 2 with the wrong password: refused.
    assert client.post("/api/v1/account/delete/confirm", headers=headers,
                       json={"password": "Wrong1234", "confirm": True}).status_code == 401
    # Step 2, properly: everything personal is deleted.
    done = client.post("/api/v1/account/delete/confirm", headers=headers,
                       json={"password": PASSWORD, "confirm": True})
    assert done.status_code == 200, done.text
    summary = done.json()
    assert summary["deleted"]["users"] == 1
    assert summary["deleted"]["memories"] == 1
    assert len(summary["retained"]) == 3
    # The user can never log in again.
    assert client.post("/api/auth/login",
                       json={"username": "owner1", "password": PASSWORD}).status_code == 401
    # Retention limits, checked in the database: the user row is gone,
    # the deletion record is kept anonymised, audit rows are kept with
    # user_id NULL.
    db_session.expire_all()
    assert db_session.query(User).count() == 0
    kept = db_session.query(AccountDeletionRequest).all()
    assert len(kept) == 1
    assert kept[0].status == "completed"
    assert kept[0].user_id is None
    assert kept[0].username_hash  # hash only — the name itself is gone
    assert db_session.query(AuditLog).count() >= 1
    assert all(row.user_id is None for row in db_session.query(AuditLog).all())


def test_account_deletion_cancel(client):
    headers = _auth(client)
    assert client.post("/api/v1/account/delete/request", headers=headers,
                       json={"password": PASSWORD}).status_code == 201
    assert client.post("/api/v1/account/delete/cancel", headers=headers).json() == {"cancelled": True}
    assert client.get("/api/v1/account/delete/status", headers=headers).json() == {"pending": None}
    # Cancelling again: nothing pending.
    assert client.post("/api/v1/account/delete/cancel", headers=headers).json() == {"cancelled": False}
    # And confirming without a request is refused.
    assert client.post("/api/v1/account/delete/confirm", headers=headers,
                       json={"password": PASSWORD, "confirm": True}).status_code == 400
    # The account still works.
    assert client.get("/api/auth/me", headers=headers).status_code == 200


# ---------------------------------------------------------------------------
# 7. Free infrastructure honesty + wake measurement (T-25, local part)
# ---------------------------------------------------------------------------


def test_free_tier_summary_states_no_true_247():
    summary = free_tier_summary(Settings(database_url="sqlite:////tmp/x.db"))
    assert summary["free_only"] is True
    assert summary["true_24_7"] is False
    assert summary["free_servers_sleep"] is True
    assert len(summary["providers"]) == 6
    assert all(p["status"] == "needs-credentials" for p in summary["providers"])


def test_provider_statuses_detect_postgres_url():
    statuses = provider_statuses(
        Settings(database_url="postgresql://u:p@localhost:5432/db")
    )
    neon = [p for p in statuses if p["name"] == "neon_postgres"][0]
    assert neon["status"] == "configured"
    assert neon["configured"] is True


class _OkHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


def test_wake_measurement_local_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        result = measure_wake(url)
        assert result["woke"] is True
        assert result["status_code"] == 200
        assert result["seconds"] < WAKE_TIMEOUT_SECONDS
        assert result["within_threshold"] is True
    finally:
        server.shutdown()
        server.server_close()
    # A dead port: reported as not woken, never as a pass.
    dead = measure_wake("http://127.0.0.1:1/")
    assert dead["woke"] is False
    assert dead["within_threshold"] is False
    assert dead["error"]


# ---------------------------------------------------------------------------
# 8. No secrets in the client (T-27)
# ---------------------------------------------------------------------------


def test_no_secrets_in_client():
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    findings = scan_files((
        os.path.join(repo, "frontend", "app.js"),
        os.path.join(repo, "frontend", "index.html"),
        os.path.join(repo, "frontend", "styles.css"),
    ))
    assert findings == []


def test_secrets_scanner_catches_a_planted_key(tmp_path):
    planted = tmp_path / "bad.js"
    planted.write_text('const key = "sk-abcdefghijklmnop123456";\n', encoding="utf-8")
    findings = scan_files((str(planted),))
    assert len(findings) == 1
    assert findings[0]["pattern"] == "OpenAI-style key"
    clean = tmp_path / "ok.js"
    clean.write_text('password: $("loginPassword").value\n', encoding="utf-8")
    assert scan_files((str(clean),)) == []  # reading a typed password is not a secret


# ---------------------------------------------------------------------------
# 9. Backup / restore CLI (T-38)
# ---------------------------------------------------------------------------


def test_backup_restore_roundtrip(client, db_session, tmp_path):
    from scripts.cloud_backup import (
        build_cloud_backup_file,
        restore_cloud_backup_file,
        verify_cloud_backup_file,
    )

    headers = _auth(client)
    assert client.post("/api/memory", headers=headers,
                       json={"content": "backup me", "kind": "note"}).status_code == 201
    client.put("/api/memory/preferences/theme", headers=headers, json={"value": "dark"})
    owner = db_session.query(User).filter(User.username == "owner1").first()
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'cli.db'}")
    backup_path = str(tmp_path / "backup.json")
    envelope = build_cloud_backup_file(db_session, settings, backup_path, owner.id)
    assert envelope["encrypted"] is True
    assert envelope["source"]["schema_version"] == 5  # Phase 13: schema v5
    assert envelope["source"]["git_head"]  # provenance recorded
    assert os.path.exists(backup_path)
    verified = verify_cloud_backup_file(backup_path)
    assert verified["ok"] is True
    assert verified["memories"] == 1
    # Wipe the memory, then restore: the data comes back intact.
    db_session.query(Memory).filter(Memory.user_id == owner.id).delete()
    db_session.commit()
    result = restore_cloud_backup_file(db_session, settings, backup_path, owner.id, mode="merge")
    assert result["memory"]["counts"]["memories"]["imported"] == 1
    db_session.expire_all()
    assert db_session.query(Memory).filter(Memory.user_id == owner.id).count() == 1


def test_backup_verify_fails_with_wrong_key(client, db_session, tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    from scripts.cloud_backup import build_cloud_backup_file, verify_cloud_backup_file
    from security.backup import BackupValidationError

    headers = _auth(client)
    owner = db_session.query(User).filter(User.username == "owner1").first()
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'cli2.db'}")
    backup_path = str(tmp_path / "backup2.json")
    build_cloud_backup_file(db_session, settings, backup_path, owner.id)
    # Rotate the key: the encrypted backup must NOT open with it.
    monkeypatch.setenv("UNIQUE_AI_SECRET_KEY", Fernet.generate_key().decode())
    with pytest.raises(BackupValidationError):
        verify_cloud_backup_file(backup_path)


def test_backup_cli_verify_subcommand(client, db_session, tmp_path):
    from scripts.cloud_backup import build_cloud_backup_file

    headers = _auth(client)
    owner = db_session.query(User).filter(User.username == "owner1").first()
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'cli3.db'}")
    backup_path = str(tmp_path / "backup3.json")
    build_cloud_backup_file(db_session, settings, backup_path, owner.id)
    proc = subprocess.run(
        [sys.executable, "scripts/cloud_backup.py", "verify", "--in", backup_path],
        capture_output=True, text=True, timeout=60,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["ok"] is True


# ---------------------------------------------------------------------------
# 10. SyncChange history is queryable per entity (T-24 evidence)
# ---------------------------------------------------------------------------


def test_sync_history_records_every_version(db_session):
    from security.auth import register_user

    user = register_user(db_session, "histowner", PASSWORD)
    for value in ("a", "b", "c"):
        push_change(db_session, user.id, "preference", "k", "update",
                    {"key": "k", "value": value})
    rows = db_session.query(SyncChange).filter(
        SyncChange.user_id == user.id, SyncChange.entity_type == "preference"
    ).order_by(SyncChange.version).all()
    assert [json.loads(r.payload)["value"] for r in rows] == ["a", "b", "c"]
    assert rows[2].loser_payload is not None
    assert json.loads(rows[2].loser_payload)["value"] == "b"
