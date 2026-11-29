"""Security + Master Lock tests (Master Plan 1, Phase 13, plan §12).

Covers: per-agent permissions (defaults, owner-only changes,
confirmation, enforcement at workspace navigate, agent tasks, the
task engine and integration draft/confirm), the audit API, full-app
backup/restore round-trips, the emergency-stop → locked (423) →
unlock cycle, confirmation on every destructive endpoint, the rule
that an agent context can never touch security controls, and the
WebAuthn ceremony (real P-256 signatures, built locally — no
authenticator hardware needed for the code paths).
"""

from __future__ import annotations

import hashlib
import json
import secrets

import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from security.webauthn import (
    ChallengeStore,
    WebAuthnError,
    b64url_decode,
    b64url_encode,
    cbor_decode,
    cbor_encode,
    verify_assertion,
    verify_registration,
)

AGENTS = ("ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS")


def _owner_headers(client):
    client.post("/api/auth/register", json={"username": "owner", "password": "Password123"})
    login = client.post("/api/auth/login", json={"username": "owner", "password": "Password123"})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _guest_headers(client):
    client.post("/api/auth/register", json={"username": "guest", "password": "GuestPass123"})
    login = client.post("/api/auth/login", json={"username": "guest", "password": "GuestPass123"})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _agent_headers(headers, agent):
    return {**headers, "X-Agent-Name": agent}


def _revoke(client, headers, agent, permission):
    resp = client.post(
        f"/api/security/agents/{agent}/permissions",
        json={"permissions": {permission: False}, "confirm": True},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return resp


def _audit_events(client, headers, **params):
    resp = client.get("/api/security/audit", params=params, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---------------------------------------------------------------------------
# Permissions: defaults, management, confirmation, auth
# ---------------------------------------------------------------------------


def test_permissions_default_to_all_granted(client):
    headers = _owner_headers(client)
    resp = client.get("/api/security/agents", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert [a["name"] for a in body["agents"]] == list(AGENTS)
    for agent in body["agents"]:
        assert agent["permissions"] == {
            "browse": True, "send_publish": True, "files": True,
            "integrations": True, "voice": True, "tasks": True,
        }
    assert set(body["definitions"]) == {
        "browse", "send_publish", "files", "integrations", "voice", "tasks",
    }


def test_permissions_require_owner_auth(client):
    assert client.get("/api/security/agents").status_code == 401
    _owner_headers(client)
    guest = _guest_headers(client)
    assert client.get("/api/security/agents", headers=guest).status_code == 403
    assert client.post(
        "/api/security/agents/NOVA/permissions",
        json={"permissions": {"browse": False}, "confirm": True},
        headers=guest,
    ).status_code == 403


def test_set_permissions_needs_confirmation(client):
    headers = _owner_headers(client)
    resp = client.post(
        "/api/security/agents/NOVA/permissions",
        json={"permissions": {"browse": False}},
        headers=headers,
    )
    assert resp.status_code == 400
    assert "confirm" in resp.json()["detail"]
    # Nothing changed.
    after = client.get("/api/security/agents/NOVA/permissions", headers=headers)
    assert after.json()["permissions"]["browse"] is True


def test_set_permissions_round_trip_and_audit(client):
    headers = _owner_headers(client)
    resp = client.post(
        "/api/security/agents/NOVA/permissions",
        json={"permissions": {"browse": False, "voice": False}, "confirm": True},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["permissions"]["browse"] is False
    assert resp.json()["permissions"]["voice"] is False
    assert resp.json()["permissions"]["files"] is True
    events = _audit_events(client, headers, event="security.permissions_changed")
    assert events["total"] >= 1
    assert "NOVA" in events["events"][0]["detail"]
    assert "browse=revoked" in events["events"][0]["detail"]


def test_set_permissions_rejects_bad_input(client):
    headers = _owner_headers(client)
    assert client.post(
        "/api/security/agents/NOVA/permissions",
        json={"permissions": {"fly": False}, "confirm": True},
        headers=headers,
    ).status_code == 400
    assert client.post(
        "/api/security/agents/NOVA/permissions",
        json={"permissions": {"browse": "no"}, "confirm": True},
        headers=headers,
    ).status_code == 400
    assert client.post(
        "/api/security/agents/DANIAL/permissions",
        json={"permissions": {"browse": False}, "confirm": True},
        headers=headers,
    ).status_code == 400
    assert client.get(
        "/api/security/agents/DANIAL/permissions", headers=headers
    ).status_code == 404


# ---------------------------------------------------------------------------
# Agents can never touch security controls
# ---------------------------------------------------------------------------


def test_agent_context_cannot_change_permissions(client):
    headers = _owner_headers(client)
    resp = client.post(
        "/api/security/agents/NOVA/permissions",
        json={"permissions": {"browse": True}, "confirm": True},
        headers=_agent_headers(headers, "NOVA"),
    )
    assert resp.status_code == 403
    assert "Agents may never" in resp.json()["detail"]
    events = _audit_events(client, headers, event="security.agent_refused")
    assert events["total"] >= 1


def test_agent_context_cannot_use_security_endpoints(client):
    headers = _owner_headers(client)
    agent = _agent_headers(headers, "ORION")
    assert client.post(
        "/api/security/emergency-stop", json={"confirm": True}, headers=agent
    ).status_code == 403
    assert client.post(
        "/api/security/unlock", json={"confirm": True}, headers=agent
    ).status_code == 403
    assert client.get("/api/security/audit", headers=agent).status_code == 403
    assert client.get("/api/security/backup", headers=agent).status_code == 403
    assert client.get("/api/security/biometrics", headers=agent).status_code == 403
    assert client.post(
        "/api/security/biometrics/register/begin", json={}, headers=agent
    ).status_code == 403
    # And an agent context cannot switch persona, change settings, or
    # chat as the owner either.
    assert client.post(
        "/api/personas/switch", json={"persona": "unique"}, headers=agent
    ).status_code == 403
    assert client.put(
        "/api/memory/preferences/theme", json={"value": "dark"}, headers=agent
    ).status_code == 403
    assert client.post(
        "/api/brain/chat", json={"message": "hello"}, headers=agent
    ).status_code == 403


# ---------------------------------------------------------------------------
# Permission enforcement at the point of action
# ---------------------------------------------------------------------------


def test_workspace_navigate_refused_without_browse(client):
    headers = _owner_headers(client)
    _revoke(client, headers, "NOVA", "browse")
    resp = client.post(
        "/api/workspaces/NOVA/navigate",
        json={"url": "https://example.com"},
        headers=headers,
    )
    assert resp.status_code == 403
    assert "browse" in resp.json()["detail"]
    events = _audit_events(client, headers, event="security.permission_denied")
    assert events["total"] >= 1
    assert "NOVA" in events["events"][0]["detail"]
    # ORION still holds browse — its permission map is untouched.
    orion = client.get("/api/security/agents/ORION/permissions", headers=headers)
    assert orion.json()["permissions"]["browse"] is True


def test_agent_context_workspace_navigate_refused_without_browse(client):
    headers = _owner_headers(client)
    _revoke(client, headers, "NOVA", "browse")
    resp = client.post(
        "/api/workspaces/NOVA/navigate",
        json={"url": "https://example.com"},
        headers=_agent_headers(headers, "NOVA"),
    )
    assert resp.status_code == 403


def test_agent_task_refused_without_permission(client):
    headers = _owner_headers(client)
    _revoke(client, headers, "NEXUS", "tasks")
    resp = client.post(
        "/api/agents/NEXUS/task",
        json={"title": "Write a function", "capability": "coding"},
        headers=headers,
    )
    assert resp.status_code == 403
    assert "tasks" in resp.json()["detail"]
    # Same agent, a capability it still holds, works.
    resp = client.post(
        "/api/agents/NEXUS/task",
        json={"title": "What is the capital of France?", "capability": "research"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "done"


def test_distribute_reroutes_around_revoked_permission(client):
    headers = _owner_headers(client)
    _revoke(client, headers, "ORION", "browse")
    resp = client.post(
        "/api/tasks/distribute",
        json={"request": "What is the capital of France?"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "done"
    assert body["subtasks"][0]["agent_name"] != "ORION"


def test_distribute_fails_honestly_when_nobody_has_permission(client):
    headers = _owner_headers(client)
    for agent in AGENTS:
        _revoke(client, headers, agent, "browse")
    resp = client.post(
        "/api/tasks/distribute",
        json={"request": "What is the capital of France?"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "failed"
    assert "lacks the 'browse' permission" in body["subtasks"][0]["result"]
    assert "FAILED" in body["combined_answer"]


def test_integration_draft_refused_without_integrations_permission(client):
    headers = _owner_headers(client)
    _revoke(client, headers, "PIXEL", "integrations")
    resp = client.post(
        "/api/integrations/whatsapp/draft",
        json={"action": "send_message", "payload": {"to": "+96812345678", "body": "hi"}},
        headers=_agent_headers(headers, "PIXEL"),
    )
    assert resp.status_code == 403
    assert "integrations" in resp.json()["detail"]
    # The owner drafting directly still works (draft executes nothing).
    resp = client.post(
        "/api/integrations/whatsapp/draft",
        json={"action": "send_message", "payload": {"to": "+96812345678", "body": "hi"}},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "pending"


# ---------------------------------------------------------------------------
# Audit API
# ---------------------------------------------------------------------------


def test_audit_api_lists_events_with_filters_and_pagination(client):
    headers = _owner_headers(client)
    client.post("/api/auth/logout", headers=headers)
    login = client.post("/api/auth/login", json={"username": "owner", "password": "Password123"})
    headers = {"Authorization": f"Bearer {login.json()['token']}"}
    all_events = _audit_events(client, headers)
    assert all_events["total"] >= 3
    assert all_events["events"][0]["event"] == "auth.login_success"
    logins = _audit_events(client, headers, event="auth.login_success")
    assert logins["total"] >= 1
    assert all(e["event"] == "auth.login_success" for e in logins["events"])
    page = _audit_events(client, headers, limit=1, offset=0)
    assert len(page["events"]) == 1
    assert page["total"] == all_events["total"]
    unknown = _audit_events(client, headers, event="no.such.event")
    assert unknown["total"] == 0
    assert client.get("/api/security/audit", headers=headers).status_code == 200
    assert client.get("/api/security/audit").status_code == 401


def test_voice_settings_change_is_audited(client):
    headers = _owner_headers(client)
    resp = client.post(
        "/api/voice/settings",
        json={"persona": "unica", "rate": 1.25},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    events = _audit_events(client, headers, event="voice.settings_changed")
    assert events["total"] >= 1
    assert "unica" in events["events"][0]["detail"]


# ---------------------------------------------------------------------------
# Full backup + restore
# ---------------------------------------------------------------------------


def test_full_backup_round_trip_merge(client):
    headers = _owner_headers(client)
    created = client.post(
        "/api/memory",
        json={"content": "The user likes Iqbal.", "kind": "learning", "persona": "shared", "title": "Poetry"},
        headers=headers,
    )
    assert created.status_code == 201
    resp = client.get("/api/security/backup", headers=headers)
    assert resp.status_code == 200
    envelope = resp.json()
    assert envelope["format"] == "unique-ai-full-backup"
    assert envelope["encrypted"] is True
    assert envelope["id"]
    # The envelope must not contain any credential value: decrypt and
    # check the shape (metadata only, no secret values anywhere).
    key = Fernet.generate_key()  # NOT the real key — must fail to decrypt
    with pytest.raises(Exception):
        Fernet(key).decrypt(envelope["data"].encode())
    import os

    real_key = os.environ["UNIQUE_AI_SECRET_KEY"]
    document = json.loads(Fernet(real_key.encode()).decrypt(envelope["data"].encode()))
    assert document["memory"]["memories"][0]["content"] == "The user likes Iqbal."
    assert document["agent_permissions"]["NOVA"]["browse"] is True
    assert all(
        set(entry) == {"name", "status", "configured_credentials"}
        for entry in document["integrations"]
    )
    assert "UNIQUE_AI_SECRET_KEY" not in json.dumps(document)

    # Wipe the memory, then restore — merge brings it back.
    memory_id = created.json()["id"]
    assert client.delete(f"/api/memory/{memory_id}", params={"confirm": "true"}, headers=headers).status_code == 200
    assert client.get("/api/memory/search", params={"q": "Iqbal"}, headers=headers).json()["memories"] == []
    # No confirmation / wrong id → refused, nothing changes.
    assert client.post(
        "/api/security/restore",
        json={"backup": envelope, "mode": "merge", "backup_id": envelope["id"]},
        headers=headers,
    ).status_code == 400
    assert client.post(
        "/api/security/restore",
        json={"backup": envelope, "mode": "merge", "confirm": True, "backup_id": "wrong-id"},
        headers=headers,
    ).status_code == 400
    restored = client.post(
        "/api/security/restore",
        json={"backup": envelope, "mode": "merge", "confirm": True, "backup_id": envelope["id"]},
        headers=headers,
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["memory"]["counts"]["memories"]["imported"] == 1
    found = client.get("/api/memory/search", params={"q": "Iqbal"}, headers=headers)
    assert len(found.json()["memories"]) == 1
    assert found.json()["memories"][0]["content"] == "The user likes Iqbal."
    events = _audit_events(client, headers, event="security.backup_restored")
    assert events["total"] >= 1


def test_full_backup_restore_replace(client):
    headers = _owner_headers(client)
    client.post(
        "/api/memory",
        json={"content": "Keep me.", "kind": "note", "persona": "shared", "title": "Kept"},
        headers=headers,
    )
    envelope = client.get("/api/security/backup", headers=headers).json()
    client.post(
        "/api/memory",
        json={"content": "Drop me.", "kind": "note", "persona": "shared", "title": "Dropped"},
        headers=headers,
    )
    assert len(client.get("/api/memory", headers=headers).json()) == 2
    restored = client.post(
        "/api/security/restore",
        json={"backup": envelope, "mode": "replace", "confirm": True, "backup_id": envelope["id"]},
        headers=headers,
    )
    assert restored.status_code == 200, restored.text
    memories = client.get("/api/memory", headers=headers).json()
    assert [m["title"] for m in memories] == ["Kept"]


def test_backup_rejects_bad_envelope(client):
    headers = _owner_headers(client)
    assert client.post(
        "/api/security/restore",
        json={"backup": {"format": "nope"}, "mode": "merge", "confirm": True, "backup_id": "x"},
        headers=headers,
    ).status_code == 400


# ---------------------------------------------------------------------------
# Emergency stop / Master Lock
# ---------------------------------------------------------------------------


def test_emergency_stop_lock_unlock_cycle(client):
    headers = _owner_headers(client)
    assert client.post(
        "/api/security/emergency-stop", json={}, headers=headers
    ).status_code == 400
    stopped = client.post(
        "/api/security/emergency-stop", json={"confirm": True}, headers=headers
    )
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["locked"] is True
    assert stopped.json()["workspaces_closed_count"] == 0

    status = client.get("/api/security/status", headers=headers)
    assert status.json()["locked"] is True
    assert status.json()["locked_by"] == "owner"
    system = client.get("/api/system/status", headers=headers)
    assert system.json()["locked"] is True

    # Reads still work while locked; mutations refuse with 423.
    assert client.get("/api/agents", headers=headers).status_code == 200
    assert client.get("/api/security/audit", headers=headers).status_code == 200
    for method, path, body in [
        ("POST", "/api/brain/chat", {"message": "hello"}),
        ("POST", "/api/agents/NOVA/task", {"title": "x"}),
        ("POST", "/api/tasks/distribute", {"request": "hello"}),
        ("POST", "/api/workspaces/NOVA/navigate", {"url": "https://example.com"}),
        ("POST", "/api/memory", {"content": "x", "kind": "note"}),
        ("POST", "/api/personas/switch", {"persona": "unique"}),
        ("POST", "/api/voice/settings", {"persona": "unica", "rate": 1.0}),
        ("POST", "/api/security/agents/NOVA/permissions", {"permissions": {"browse": True}, "confirm": True}),
    ]:
        resp = client.request(method, path, json=body, headers=headers)
        assert resp.status_code == 423, (path, resp.status_code, resp.text)
    events = _audit_events(client, headers, event="security.emergency_stop")
    assert events["total"] >= 1

    # Unlock needs confirmation too; then everything works again.
    assert client.post(
        "/api/security/unlock", json={}, headers=headers
    ).status_code == 400
    unlocked = client.post(
        "/api/security/unlock", json={"confirm": True}, headers=headers
    )
    assert unlocked.status_code == 200
    assert unlocked.json()["locked"] is False
    assert client.get("/api/system/status", headers=headers).json()["locked"] is False
    chat = client.post("/api/brain/chat", json={"message": "What is the capital of France?"}, headers=headers)
    assert chat.status_code == 200, chat.text
    events = _audit_events(client, headers, event="security.unlocked")
    assert events["total"] >= 1


def test_lock_survives_relogin(client):
    headers = _owner_headers(client)
    client.post("/api/security/emergency-stop", json={"confirm": True}, headers=headers)
    login = client.post("/api/auth/login", json={"username": "owner", "password": "Password123"})
    assert login.status_code == 200
    fresh = {"Authorization": f"Bearer {login.json()['token']}"}
    assert client.get("/api/security/status", headers=fresh).json()["locked"] is True
    assert client.post("/api/brain/chat", json={"message": "hi"}, headers=fresh).status_code == 423
    assert client.post("/api/security/unlock", json={"confirm": True}, headers=fresh).status_code == 200


# ---------------------------------------------------------------------------
# Confirmation on destructive endpoints
# ---------------------------------------------------------------------------


def test_memory_delete_needs_confirmation(client):
    headers = _owner_headers(client)
    created = client.post(
        "/api/memory",
        json={"content": "Do not lose me yet.", "kind": "note", "persona": "shared", "title": "Keep"},
        headers=headers,
    )
    memory_id = created.json()["id"]
    assert client.delete(f"/api/memory/{memory_id}", headers=headers).status_code == 400
    assert client.get("/api/memory/search", params={"q": "lose"}, headers=headers).json()["memories"]
    assert client.delete(
        f"/api/memory/{memory_id}", params={"confirm": "true"}, headers=headers
    ).status_code == 200
    assert client.delete(
        f"/api/memory/{memory_id}", params={"confirm": "true"}, headers=headers
    ).status_code == 404


def test_conversation_delete_needs_confirmation(client):
    headers = _owner_headers(client)
    chat = client.post("/api/brain/chat", json={"message": "What is the capital of France?"}, headers=headers)
    assert chat.status_code == 200
    conv_id = chat.json()["conversation_id"]
    assert client.delete(f"/api/memory/conversations/{conv_id}", headers=headers).status_code == 400
    assert client.get(f"/api/memory/conversations/{conv_id}", headers=headers).status_code == 200
    assert client.delete(
        f"/api/memory/conversations/{conv_id}", params={"confirm": "true"}, headers=headers
    ).status_code == 200
    assert client.get(f"/api/memory/conversations/{conv_id}", headers=headers).status_code == 404


def test_close_all_workspaces_needs_confirmation(client):
    headers = _owner_headers(client)
    assert client.post("/api/workspaces/close-all", json={}, headers=headers).status_code == 400
    resp = client.post("/api/workspaces/close-all", json={"confirm": True}, headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["count"] == 0
    events = _audit_events(client, headers, event="workspace.close_all")
    assert events["total"] >= 1


# ---------------------------------------------------------------------------
# WebAuthn: CBOR, challenge store, ceremonies (real P-256 keys)
# ---------------------------------------------------------------------------

RP_ID = "localhost"
ORIGIN = "http://localhost:5000"


def _make_key():
    private = ec.generate_private_key(ec.SECP256R1())
    numbers = private.public_key().public_numbers()
    return private, numbers.x.to_bytes(32, "big"), numbers.y.to_bytes(32, "big")


def _raw_signature(private, data: bytes) -> bytes:
    der = private.sign(data, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def _build_registration(private, x, y, challenge, *, fmt="none", bad_sig=False):
    cred_id = secrets.token_bytes(32)
    cose_key = {1: 2, 3: -7, -1: 1, -2: x, -3: y}
    auth_data = (
        hashlib.sha256(RP_ID.encode()).digest()
        + bytes([0x41])  # UP + AT
        + (0).to_bytes(4, "big")
        + bytes(16)  # AAGUID
        + len(cred_id).to_bytes(2, "big")
        + cred_id
        + cbor_encode(cose_key)
    )
    client_data = json.dumps(
        {"type": "webauthn.create", "challenge": challenge, "origin": ORIGIN}
    ).encode()
    if fmt == "packed":
        sig = _raw_signature(private, auth_data + hashlib.sha256(client_data).digest())
        if bad_sig:
            sig = bytes([sig[0] ^ 1]) + sig[1:]
        att_stmt = {"alg": -7, "sig": sig}
    else:
        att_stmt = {}
    attestation = cbor_encode({"fmt": fmt, "attStmt": att_stmt, "authData": auth_data})
    return {
        "id": b64url_encode(cred_id),
        "rawId": b64url_encode(cred_id),
        "type": "public-key",
        "response": {
            "clientDataJSON": b64url_encode(client_data),
            "attestationObject": b64url_encode(attestation),
        },
    }


def test_cbor_round_trip():
    value = {"fmt": "none", "n": -7, "b": b"\x01\x02", "arr": [1, "two", True, None]}
    decoded, consumed = cbor_decode(cbor_encode(value))
    assert decoded == value
    assert consumed == len(cbor_encode(value))


def test_challenge_store_single_use_and_expiry():
    store = ChallengeStore()
    challenge = store.issue(1, "register")
    assert store.consume(1, "register", challenge) is True
    assert store.consume(1, "register", challenge) is False  # replay fails
    assert store.consume(1, "register", "bogus") is False
    other = store.issue(2, "register")
    assert store.consume(1, "register", other) is False  # wrong user
    expiring = store.issue(1, "authenticate")
    store._challenges[(1, "authenticate")] = (expiring, 0.0)  # already expired
    assert store.consume(1, "authenticate", expiring) is False


def test_webauthn_registration_none_and_packed():
    private, x, y = _make_key()
    challenge = b64url_encode(secrets.token_bytes(32))
    for fmt in ("none", "packed"):
        credential = _build_registration(private, x, y, challenge, fmt=fmt)
        verified = verify_registration(
            credential,
            rp_id=RP_ID,
            allowed_origins=[ORIGIN],
            expected_challenge=challenge,
        )
        assert verified["credential_id"] == credential["id"]
        assert b64url_decode(verified["public_key"]) == b"\x04" + x + y
        assert verified["sign_count"] == 0


def test_webauthn_registration_rejects_bad_challenge_origin_and_sig():
    private, x, y = _make_key()
    challenge = b64url_encode(secrets.token_bytes(32))
    credential = _build_registration(private, x, y, challenge)
    with pytest.raises(WebAuthnError):
        verify_registration(
            credential, rp_id=RP_ID, allowed_origins=[ORIGIN],
            expected_challenge="different-challenge",
        )
    with pytest.raises(WebAuthnError):
        verify_registration(
            credential, rp_id="evil.example", allowed_origins=[ORIGIN],
            expected_challenge=challenge,
        )
    bad = _build_registration(private, x, y, challenge, fmt="packed", bad_sig=True)
    with pytest.raises(WebAuthnError):
        verify_registration(
            bad, rp_id=RP_ID, allowed_origins=[ORIGIN], expected_challenge=challenge,
        )


def _build_assertion(private, cred_id_b64, challenge, *, sign_count=1, bad_sig=False):
    auth_data = (
        hashlib.sha256(RP_ID.encode()).digest()
        + bytes([0x01])  # UP
        + sign_count.to_bytes(4, "big")
    )
    client_data = json.dumps(
        {"type": "webauthn.get", "challenge": challenge, "origin": ORIGIN}
    ).encode()
    sig = _raw_signature(private, auth_data + hashlib.sha256(client_data).digest())
    if bad_sig:
        sig = bytes([sig[0] ^ 1]) + sig[1:]
    return {
        "id": cred_id_b64,
        "rawId": cred_id_b64,
        "type": "public-key",
        "response": {
            "clientDataJSON": b64url_encode(client_data),
            "authenticatorData": b64url_encode(auth_data),
            "signature": b64url_encode(sig),
        },
    }


def test_webauthn_assertion_verifies_and_counter_guards_clone(db_session):
    from database.models import WebAuthnCredential

    private, x, y = _make_key()
    challenge = b64url_encode(secrets.token_bytes(32))
    credential = _build_registration(private, x, y, challenge)
    verified = verify_registration(
        credential, rp_id=RP_ID, allowed_origins=[ORIGIN], expected_challenge=challenge,
    )
    row = WebAuthnCredential(
        user_id=1,
        credential_id=verified["credential_id"],
        public_key=verified["public_key"],
        sign_count=0,
        name="Test device",
    )
    db_session.add(row)
    db_session.commit()

    auth_challenge = b64url_encode(secrets.token_bytes(32))
    assertion = _build_assertion(private, verified["credential_id"], auth_challenge, sign_count=1)
    assert verify_assertion(
        assertion, rp_id=RP_ID, allowed_origins=[ORIGIN],
        expected_challenge=auth_challenge, credential_row=row,
    ) == 1
    # A counter that goes backwards means a cloned authenticator.
    row.sign_count = 5
    stale = _build_assertion(private, verified["credential_id"], auth_challenge, sign_count=3)
    with pytest.raises(WebAuthnError):
        verify_assertion(
            stale, rp_id=RP_ID, allowed_origins=[ORIGIN],
            expected_challenge=auth_challenge, credential_row=row,
        )
    # A forged signature fails.
    forged = _build_assertion(private, verified["credential_id"], auth_challenge, sign_count=6, bad_sig=True)
    with pytest.raises(WebAuthnError):
        verify_assertion(
            forged, rp_id=RP_ID, allowed_origins=[ORIGIN],
            expected_challenge=auth_challenge, credential_row=row,
        )


def test_webauthn_api_enrol_verify_remove(client):
    headers = _owner_headers(client)
    status = client.get("/api/security/biometrics", headers=headers)
    assert status.status_code == 200
    assert status.json()["enrolled_count"] == 0
    assert status.json()["platform_authenticator"] == "not-checked"
    assert status.json()["rp_id"] == "localhost"

    begin = client.post(
        "/api/security/biometrics/register/begin", json={"name": "Test device"}, headers=headers
    )
    assert begin.status_code == 200, begin.text
    assert begin.json()["attestation"] == "none"
    challenge = begin.json()["challenge"]
    private, x, y = _make_key()
    credential = _build_registration(private, x, y, challenge)
    done = client.post(
        "/api/security/biometrics/register/complete",
        json={"credential": credential, "name": "Test device"},
        headers=headers,
    )
    assert done.status_code == 200, done.text
    assert done.json()["enrolled"] is True
    cred_id = done.json()["credential_id"]
    assert client.get("/api/security/biometrics", headers=headers).json()["enrolled_count"] == 1
    # Replaying the same ceremony (challenge already consumed) fails.
    assert client.post(
        "/api/security/biometrics/register/complete",
        json={"credential": credential, "name": "Test device"},
        headers=headers,
    ).status_code == 400

    auth_begin = client.post(
        "/api/security/biometrics/authenticate/begin", json={}, headers=headers
    )
    assert auth_begin.status_code == 200, auth_begin.text
    auth_challenge = auth_begin.json()["challenge"]
    assertion = _build_assertion(private, cred_id, auth_challenge, sign_count=1)
    verified = client.post(
        "/api/security/biometrics/authenticate/complete",
        json={"assertion": assertion},
        headers=headers,
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["verified"] is True
    events = _audit_events(client, headers, event="security.biometric_verified")
    assert events["total"] >= 1

    assert client.delete(
        f"/api/security/biometrics/{cred_id}", headers=headers
    ).status_code == 400
    removed = client.delete(
        f"/api/security/biometrics/{cred_id}", params={"confirm": "true"}, headers=headers
    )
    assert removed.status_code == 200
    assert client.get("/api/security/biometrics", headers=headers).json()["enrolled_count"] == 0
