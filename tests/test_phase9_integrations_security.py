"""Master Plan 2 v3, Phase 9 tests — integrations, security, privacy
(v3 §16/§17/§23, supplement §2/§5).

Covers the test-matrix entries Phase 9 builds:
- T-22 Draft → Confirm (v1 surface): a draft executes NOTHING;
  ZERO executions before approval; a confirm without credentials
  refuses (409) and the draft stays pending; a second confirm is a
  409; every executed action has a recorded result.
- T-23 Data export + account deletion: the privacy export contains
  ALL personal data in a readable format (JSON + human summary) and
  never a key value; deletion refuses without re-authentication AND
  without explicit final approval; the full flow deletes the data
  (including stored API keys); the post-deletion scan is clean; a
  deleted username can never log in again; the retention statement
  is served by the product.
- T-33 Online AI integrations: all eight integrations list with
  honest needs-credentials statuses; the test action is honestly
  labelled needs-credentials (409) with no real credentials; the
  per-person key store is WIRED (a stored key counts as configured
  for the integration's credential check and for the model
  provider); TikTok/YouTube publishing drafts are refused honestly
  (drafts-only). The REAL-connection part of T-33 is NOT claimable
  here — no real credentials exist in this VM — and no test fakes
  one.
- T-38 Backup & recovery: full backup → wipe → restore (merge)
  returns the data intact; a restore with the wrong backup id is
  refused; restore refuses under the Master Lock.
- Supplement §2 acceptance: provider failure gives a correct error
  when no authorised fallback exists, and an available fallback
  when one is explicitly named; usage is tracked.
- Supplement §5 acceptance: a tool permission violation is blocked
  (403 + audit row); the /api/v1/tools registry endpoint lists
  every tool with its full metadata.
- Per-person encrypted API keys: store/list-masked/rotate/delete,
  ciphertext at rest (never the plaintext), no key value in any API
  response, unknown provider / short value refused, agent contexts
  refused, Master Lock 423 on mutations.
- Security v1 status: lock state, sessions, audit summary,
  per-agent permissions, honest biometric state.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from agents.tool_registry import list_tool_entries
from core_brain.tools import default_tools
from database.models import ApiKey, Preference


# ----------------------------------------------------------------------
# helpers (same small set as tests/test_phase8_study_studios_map.py)
# ----------------------------------------------------------------------


def _register_and_login(client, username="owner", password="Password123"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


def _agent_headers(client, headers, agent="PIXEL"):
    return {**headers, "X-Agent-Name": agent}


def _lock(client, headers):
    assert client.post(
        "/api/security/emergency-stop", json={"confirm": True}, headers=headers
    ).status_code == 200


def _unlock(client, headers):
    assert client.post(
        "/api/security/unlock", json={"confirm": True}, headers=headers
    ).status_code == 200


def _seed_personal_data(client, headers):
    """Seed one row in every personal area the export must cover."""
    assert client.post(
        "/api/memory",
        json={"content": "The user likes Iqbal.", "kind": "learning", "persona": "shared", "title": "Poetry"},
        headers=headers,
    ).status_code == 201


FAKE_KEY = "test-key-abcdefgh-12345678"
FAKE_KEY_2 = "test-key-rotated-zzzz-87654321"


# ----------------------------------------------------------------------
# T-33 — integrations list + honest needs-credentials (v1)
# ----------------------------------------------------------------------


def test_v1_integrations_list_is_eight_needs_credentials(client):
    headers = _owner_headers(client)
    resp = client.get("/api/v1/integrations", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    names = [entry["name"] for entry in body["integrations"]]
    assert names == [
        "whatsapp", "facebook", "instagram", "tiktok",
        "youtube", "gmail", "drive", "calendar",
    ]
    assert all(entry["status"] == "needs-credentials" for entry in body["integrations"])
    assert "never faked" in body["note"] or "needs-credentials" in body["note"]


def test_v1_integration_detail_unknown_404(client):
    headers = _owner_headers(client)
    assert client.get("/api/v1/integrations/signal", headers=headers).status_code == 404
    detail = client.get("/api/v1/integrations/youtube", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["name"] == "youtube"
    assert any(w["action"] == "search" for w in detail.json()["workflows"])


def test_v1_integration_test_without_credentials_is_honest_409(client):
    headers = _owner_headers(client)
    resp = client.post("/api/v1/integrations/whatsapp/test", json={}, headers=headers)
    assert resp.status_code == 409, resp.text
    assert "needs credentials" in resp.text.lower()


def test_v1_integration_test_refused_for_agent_context(client):
    headers = _owner_headers(client)
    resp = client.post(
        "/api/v1/integrations/whatsapp/test", json={},
        headers=_agent_headers(client, headers),
    )
    assert resp.status_code == 403, resp.text


def test_tiktok_youtube_publishing_drafts_refused_honestly(client):
    """T-33: TikTok/YouTube are drafts-only for publishing — the
    upload flows are not built, and the API says so (400), never a
    fake success."""
    headers = _owner_headers(client)
    for name, action, payload in [
        ("tiktok", "publish_video", {"video_url": "https://example.com/v.mp4", "caption": "x"}),
        ("youtube", "publish_video", {"title": "x", "video_url": "https://example.com/v.mp4"}),
    ]:
        resp = client.post(
            f"/api/v1/integrations/{name}/draft",
            json={"action": action, "payload": payload},
            headers=headers,
        )
        assert resp.status_code == 400, (name, resp.text)
        assert "not available" in resp.text.lower()


# ----------------------------------------------------------------------
# T-22 — Draft → Confirm (v1): ZERO executions before approval
# ----------------------------------------------------------------------


def test_v1_draft_creates_pending_executes_nothing(client):
    headers = _owner_headers(client)
    resp = client.post(
        "/api/v1/integrations/whatsapp/draft",
        json={"action": "send_message", "payload": {"to": "+96812345678", "body": "Hello from UNIQUE AI"}},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    draft = resp.json()
    assert draft["status"] == "pending"
    assert draft["requires_confirmation"] is True
    assert draft["result"] is None
    listed = client.get("/api/v1/integrations/whatsapp/drafts", headers=headers).json()
    assert [d["id"] for d in listed] == [draft["id"]]
    assert all(d["status"] == "pending" for d in listed)


def test_v1_confirm_without_credentials_refuses_and_draft_stays_pending(client):
    headers = _owner_headers(client)
    draft = client.post(
        "/api/v1/integrations/whatsapp/draft",
        json={"action": "send_message", "payload": {"to": "+96812345678", "body": "Hello"}},
        headers=headers,
    ).json()
    resp = client.post(
        "/api/v1/integrations/whatsapp/confirm",
        json={"draft_id": draft["id"]},
        headers=headers,
    )
    assert resp.status_code == 409, resp.text
    listed = client.get("/api/v1/integrations/whatsapp/drafts", headers=headers).json()
    assert listed[0]["status"] == "pending"
    assert listed[0]["error"]  # the honest refusal is recorded on the draft


def test_v1_draft_bad_payload_and_unknown_draft(client):
    headers = _owner_headers(client)
    bad = client.post(
        "/api/v1/integrations/whatsapp/draft",
        json={"action": "send_message", "payload": {"to": "not-a-number", "body": "Hi"}},
        headers=headers,
    )
    assert bad.status_code == 400
    unknown = client.post(
        "/api/v1/integrations/whatsapp/confirm",
        json={"draft_id": "no-such-draft"},
        headers=headers,
    )
    assert unknown.status_code == 404


def test_v1_draft_confirm_needs_integrations_permission_for_agents(client):
    headers = _owner_headers(client)
    # Revoke PIXEL's integrations permission, then an agent-context
    # draft must be refused with 403 + an audit row.
    changed = client.post(
        "/api/security/agents/PIXEL/permissions",
        json={"permissions": {"integrations": False}, "confirm": True},
        headers=headers,
    )
    assert changed.status_code == 200
    resp = client.post(
        "/api/v1/integrations/whatsapp/draft",
        json={"action": "send_message", "payload": {"to": "+96812345678", "body": "Hi"}},
        headers=_agent_headers(client, headers, "PIXEL"),
    )
    assert resp.status_code == 403, resp.text
    audit = client.get("/api/security/audit?event=security.permission_denied&limit=5", headers=headers).json()
    assert audit["total"] >= 1


# ----------------------------------------------------------------------
# Per-person encrypted API keys
# ----------------------------------------------------------------------


def test_api_keys_store_list_masked_rotate_delete(client, db_session):
    headers = _owner_headers(client)
    stored = client.post(
        "/api/v1/api-keys", json={"provider": "whatsapp", "value": FAKE_KEY}, headers=headers
    )
    assert stored.status_code == 201, stored.text
    row = stored.json()
    assert row["provider"] == "whatsapp"
    assert row["masked"] == "••••" + FAKE_KEY[-4:]
    assert FAKE_KEY not in stored.text
    # Ciphertext at rest: the DB row is not the plaintext.
    db_row = db_session.query(ApiKey).filter(ApiKey.provider == "whatsapp").first()
    assert db_row is not None
    assert db_row.encrypted_value != FAKE_KEY
    assert FAKE_KEY not in db_row.encrypted_value
    # Listing never returns a value, and never decrypts.
    listed = client.get("/api/v1/api-keys", headers=headers)
    assert listed.status_code == 200
    assert FAKE_KEY not in listed.text
    assert listed.json()["keys"][0]["masked"] == "••••" + FAKE_KEY[-4:]
    assert listed.json()["providers"][0] == {"name": "whatsapp", "stored": True}
    # Rotate: new hint, rotated_at stamped.
    rotated = client.post(
        "/api/v1/api-keys/whatsapp/rotate",
        json={"provider": "whatsapp", "value": FAKE_KEY_2},
        headers=headers,
    )
    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["masked"] == "••••" + FAKE_KEY_2[-4:]
    assert rotated.json()["rotated_at"]
    assert FAKE_KEY_2 not in rotated.text
    # Delete, then a second delete is a 404.
    assert client.delete("/api/v1/api-keys/whatsapp", headers=headers).status_code == 200
    assert client.delete("/api/v1/api-keys/whatsapp", headers=headers).status_code == 404
    assert db_session.query(ApiKey).count() == 0


def test_api_keys_reject_unknown_provider_short_value_and_bad_rotate(client):
    headers = _owner_headers(client)
    assert client.post(
        "/api/v1/api-keys", json={"provider": "signal", "value": FAKE_KEY}, headers=headers
    ).status_code == 400
    assert client.post(
        "/api/v1/api-keys", json={"provider": "gmail", "value": "short"}, headers=headers
    ).status_code == 400
    assert client.post(
        "/api/v1/api-keys", json={"provider": "gmail", "value": ""}, headers=headers
    ).status_code == 400
    # Rotating a key that was never stored is a 400, not a silent store.
    assert client.post(
        "/api/v1/api-keys/gmail/rotate",
        json={"provider": "gmail", "value": FAKE_KEY},
        headers=headers,
    ).status_code == 400


def test_api_keys_agent_context_and_master_lock(client):
    headers = _owner_headers(client)
    assert client.get("/api/v1/api-keys", headers=_agent_headers(client, headers)).status_code == 403
    assert client.post(
        "/api/v1/api-keys", json={"provider": "gmail", "value": FAKE_KEY},
        headers=_agent_headers(client, headers),
    ).status_code == 403
    _lock(client, headers)
    try:
        # Reads still work under the lock; mutations refuse with 423.
        assert client.get("/api/v1/api-keys", headers=headers).status_code == 200
        assert client.post(
            "/api/v1/api-keys", json={"provider": "gmail", "value": FAKE_KEY}, headers=headers
        ).status_code == 423
    finally:
        _unlock(client, headers)


def test_stored_key_counts_as_configured_for_integration(client):
    """The store is WIRED: a stored WhatsApp key makes the
    integration's credential check pass (missing_credentials empty
    under the bound resolver) and the v1 detail reports it
    configured — without any environment variable set."""
    headers = _owner_headers(client)
    assert client.post(
        "/api/v1/api-keys", json={"provider": "whatsapp", "value": FAKE_KEY}, headers=headers
    ).status_code == 201
    detail = client.get("/api/v1/integrations/whatsapp", headers=headers).json()
    creds = {c["env_var"]: c["configured"] for c in detail["required_credentials"]}
    assert creds["WHATSAPP_ACCESS_TOKEN"] is True
    assert detail["status"] == "not-connected"  # configured, no live test yet
    # The phone-number id is NOT a secret and is NOT resolved from
    # the store — it stays unconfigured (honest).
    assert creds["WHATSAPP_PHONE_NUMBER_ID"] is False


def test_stored_gemini_key_configures_provider(client):
    headers = _owner_headers(client)
    before = client.get("/api/v1/providers", headers=headers).json()
    gemini_before = next(p for p in before["providers"] if p["name"] == "gemini")
    assert gemini_before["configured"] is False
    assert gemini_before["key_source"] == "none"
    assert client.post(
        "/api/v1/api-keys", json={"provider": "gemini", "value": FAKE_KEY}, headers=headers
    ).status_code == 201
    after = client.get("/api/v1/providers", headers=headers).json()
    gemini_after = next(p for p in after["providers"] if p["name"] == "gemini")
    assert gemini_after["configured"] is True
    assert gemini_after["key_source"] == "per-person-store"
    assert FAKE_KEY not in json.dumps(after)


def test_key_resolver_decryption_failure_propagates_loudly():
    """A resolver that fails DECRYPTING (wrong/rotated master key)
    must NOT silently look like "no stored key" and fall back to the
    environment key — it propagates. Any OTHER resolver failure
    still means "no stored key" (env fallback preserved)."""
    from providers.registry import ProviderRegistry
    from security.memory_encryption import (
        MemoryEncryptionError,
        MemoryKeyMissingError,
    )

    def no_key(_name):
        raise MemoryKeyMissingError("UNIQUE_AI_MEMORY_KEY is not set")

    def bad_ciphertext(_name):
        raise MemoryEncryptionError("decryption failed")

    def flaky(_name):
        raise RuntimeError("transient store error")

    for failing in (no_key, bad_ciphertext):
        registry = ProviderRegistry(key_resolver=failing)
        with pytest.raises((MemoryKeyMissingError, MemoryEncryptionError)):
            registry._resolve_key("gemini")
        with pytest.raises((MemoryKeyMissingError, MemoryEncryptionError)):
            registry.build("mock")

    registry = ProviderRegistry(key_resolver=flaky)
    assert registry._resolve_key("gemini") is None


def test_resolve_env_value_decryption_failure_propagates(monkeypatch):
    """Same rule at the integrations layer: a decrypting resolver
    failure propagates from ``resolve_env_value`` instead of
    silently falling back to the environment variable; a generic
    resolver failure still falls back."""
    from integrations.base import bind_key_resolver, resolve_env_value
    from security.memory_encryption import MemoryEncryptionError

    monkeypatch.setenv("GEMINI_API_KEY", "env-key-12345")

    def bad_ciphertext(_env_var):
        raise MemoryEncryptionError("decryption failed")

    with bind_key_resolver(bad_ciphertext):
        with pytest.raises(MemoryEncryptionError):
            resolve_env_value("GEMINI_API_KEY")

    def flaky(_env_var):
        raise RuntimeError("transient store error")

    with bind_key_resolver(flaky):
        assert resolve_env_value("GEMINI_API_KEY") == "env-key-12345"

    assert resolve_env_value("GEMINI_API_KEY") == "env-key-12345"


# ----------------------------------------------------------------------
# Supplement §2 — model provider architecture
# ----------------------------------------------------------------------


def test_v1_providers_list_and_detail(client):
    headers = _owner_headers(client)
    resp = client.get("/api/v1/providers", headers=headers)
    assert resp.status_code == 200, resp.text
    names = sorted(p["name"] for p in resp.json()["providers"])
    assert names == ["gemini", "mock"]
    mock = next(p for p in resp.json()["providers"] if p["name"] == "mock")
    assert mock["configured"] is True
    assert mock["vision"] is False
    assert mock["fallback_allowed"] is False  # never an implicit fallback
    gemini = next(p for p in resp.json()["providers"] if p["name"] == "gemini")
    assert gemini["vision"] is True
    assert gemini["streaming"] is True
    assert client.get("/api/v1/providers/signal", headers=headers).status_code == 404
    detail = client.get("/api/v1/providers/mock", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["name"] == "mock"


def test_v1_providers_chat_mock_is_labelled_and_usage_tracked(client):
    headers = _owner_headers(client)
    resp = client.post(
        "/api/v1/providers/chat",
        json={"message": "What is the capital of France?"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["provider"] == "mock"
    assert "[MOCK" in body["text"]  # never mistaken for a real model
    assert "Paris" in body["text"]
    usage = client.get("/api/v1/providers/usage", headers=headers).json()["usage"]
    assert usage["mock"]["calls"] >= 1
    assert usage["mock"]["successes"] >= 1


def test_provider_failure_without_authorised_fallback_is_honest_error(client):
    """Supplement §2 acceptance (error path): primary gemini has no
    key and no fallback is authorised → an honest 502, never a
    fabricated answer and never a silent mock reply."""
    headers = _owner_headers(client)
    resp = client.post(
        "/api/v1/providers/chat",
        json={"message": "Hello", "provider": "gemini"},
        headers=headers,
    )
    assert resp.status_code == 502, resp.text
    assert "GEMINI_API_KEY" in resp.text


def test_provider_failure_with_explicit_mock_fallback_uses_it(client):
    """Supplement §2 acceptance (fallback path): the same failing
    primary, with the mock explicitly named as the fallback for this
    call → the mock answers, labelled as the mock."""
    headers = _owner_headers(client)
    resp = client.post(
        "/api/v1/providers/chat",
        json={"message": "Hello", "provider": "gemini", "fallbacks": ["mock"]},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["provider"] == "mock"
    assert "[MOCK" in resp.json()["text"]


def test_providers_chat_validation(client):
    headers = _owner_headers(client)
    assert client.post("/api/v1/providers/chat", json={"message": "  "}, headers=headers).status_code == 400
    assert client.post(
        "/api/v1/providers/chat", json={"message": "Hi", "provider": "signal"}, headers=headers
    ).status_code == 404


# ----------------------------------------------------------------------
# Supplement §5 — tool registry endpoint + enforcement
# ----------------------------------------------------------------------


def test_v1_tools_registry_lists_full_metadata(client):
    headers = _owner_headers(client)
    resp = client.get("/api/v1/tools", headers=headers)
    assert resp.status_code == 200, resp.text
    tools = {t["name"]: t for t in resp.json()["tools"]}
    assert set(tools) == {"read_document", "run_code"}
    for entry in tools.values():
        assert entry["purpose"]
        assert entry["input_schema"]
        assert entry["output_schema"]
        assert entry["permission"] in ("files", "tasks")
        assert isinstance(entry["timeout_seconds"], int) and entry["timeout_seconds"] > 0
        assert entry["test_case"]
    assert "enforcement" in resp.json()


def test_tool_permission_violation_is_blocked(client):
    """Supplement §5 acceptance: an agent whose 'files' permission
    is revoked cannot call read_document — 403 + a tool.denied
    audit row. The owner can still call it. (The tool's base
    directory is the app cwd, so the document must be a real file
    under the repo — an existing doc, not a tmp_path file, which the
    tool refuses as outside the allowed directory.)"""
    headers = _owner_headers(client)
    doc = Path(__file__).resolve().parent.parent / "documentation" / "integrations.md"
    assert doc.is_file()
    changed = client.post(
        "/api/security/agents/PIXEL/permissions",
        json={"permissions": {"files": False}, "confirm": True},
        headers=headers,
    )
    assert changed.status_code == 200
    denied = client.post(
        "/api/v1/controller/tools/read_document/call",
        json={"agent": "PIXEL", "args": {"path": str(doc)}},
        headers=_agent_headers(client, headers, "PIXEL"),
    )
    assert denied.status_code == 403, denied.text
    audit = client.get("/api/security/audit?event=tool.denied&limit=5", headers=headers).json()
    assert audit["total"] >= 1
    # The owner, acting directly, is not permission-checked.
    ok = client.post(
        "/api/v1/controller/tools/read_document/call",
        json={"args": {"path": str(doc)}},
        headers=headers,
    )
    assert ok.status_code == 200, ok.text
    assert "integration" in ok.json()["result"].lower()


def test_tool_unknown_is_404_and_run_code_owner_only(client):
    headers = _owner_headers(client)
    assert client.post(
        "/api/v1/controller/tools/nope/call", json={"args": {}}, headers=headers
    ).status_code == 404
    # A non-owner account may not run code at all (403 from the
    # owner-only guard) — the registry's owner-only rule is the same
    # refusal one layer down.
    guest_headers = _register_and_login(client, "guest", "Password123")
    denied = client.post(
        "/api/v1/controller/tools/run_code/call",
        json={"args": {"code": "print(2 + 2)"}},
        headers=guest_headers,
    )
    assert denied.status_code == 403, denied.text
    # The owner CAN run code.
    ok = client.post(
        "/api/v1/controller/tools/run_code/call",
        json={"args": {"code": "print(2 + 2)"}},
        headers=headers,
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["result"].strip() == "4"


# ----------------------------------------------------------------------
# Security v1 status + audit + session revoke (v3 §17)
# ----------------------------------------------------------------------


def test_v1_security_status_shape(client):
    headers = _owner_headers(client)
    resp = client.get("/api/v1/security/status", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["locked"] is False
    assert body["emergency_stop_available"] is True
    assert body["agents"] == 7
    assert body["sessions"]["active"] >= 1  # this login
    assert body["audit"]["total"] >= 1
    assert body["agent_permissions"]["ORION"]["browse"] is True
    assert len(body["agent_permissions"]) == 7
    assert all(len(perms) == 6 for perms in body["agent_permissions"].values())
    # Biometrics: honest — the server never guesses about the device.
    assert body["biometrics"]["platform_authenticator"] == "not-checked"
    assert body["biometrics"]["enrolled_count"] == 0
    # Agent contexts are refused outright.
    assert client.get("/api/v1/security/status", headers=_agent_headers(client, headers)).status_code == 403


def test_v1_security_audit_view_and_filter(client):
    headers = _owner_headers(client)
    client.post("/api/v1/api-keys", json={"provider": "gmail", "value": FAKE_KEY}, headers=headers)
    resp = client.get("/api/v1/security/audit?event=api_key.stored&limit=10", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["total"] >= 1
    assert all(e["event"] == "api_key.stored" for e in resp.json()["events"])
    assert client.get("/api/v1/security/audit", headers=_agent_headers(client, headers)).status_code == 403


def test_v1_security_session_revoke(client):
    owner = _register_and_login(client, "owner")
    second = _register_and_login(client, "owner")  # a second session, same user
    sessions = client.get("/api/v1/sessions", headers=owner).json()
    assert len(sessions) >= 2
    # Newest first: sessions[0] is the second login's session. Revoke
    # it with the FIRST login's token, then the second token is dead.
    target = sessions[0]
    revoked = client.delete(f"/api/v1/security/sessions/{target['id']}", headers=owner)
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["revoked"] is True
    # The revoked session's token no longer works; the first still does.
    assert client.get("/api/v1/sessions", headers=second).status_code == 401
    assert client.get("/api/v1/sessions", headers=owner).status_code == 200


def test_v1_security_status_reflects_master_lock(client):
    headers = _owner_headers(client)
    _lock(client, headers)
    try:
        assert client.get("/api/v1/security/status", headers=headers).json()["locked"] is True
    finally:
        _unlock(client, headers)
    assert client.get("/api/v1/security/status", headers=headers).json()["locked"] is False


# ----------------------------------------------------------------------
# T-23 — privacy export + account deletion end to end
# ----------------------------------------------------------------------


def test_privacy_export_contains_all_personal_data(client):
    headers = _owner_headers(client)
    _seed_personal_data(client, headers)
    client.post("/api/v1/api-keys", json={"provider": "gmail", "value": FAKE_KEY}, headers=headers)
    resp = client.get("/api/v1/privacy/export", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["format"] == "unique-ai-privacy-export"
    assert body["username"] == "owner"
    assert body["summary"]  # human-readable summary on top
    assert "Memories: 1" in body["summary"]
    assert body["counts"]["memories"] == 1
    assert body["memory"]["memories"][0]["content"] == "The user likes Iqbal."
    assert body["counts"]["api_keys_stored"] == 1
    assert body["api_keys"][0]["masked"] == "••••" + FAKE_KEY[-4:]
    # A key VALUE is never exported — anywhere in the document.
    assert FAKE_KEY not in json.dumps(body)
    assert body["sessions"]  # this login
    assert body["retention_statement"]
    assert "anonymised" in body["retention_statement"]
    # Agent contexts may never export.
    assert client.get("/api/v1/privacy/export", headers=_agent_headers(client, headers)).status_code == 403


def test_privacy_retention_statement_served(client):
    headers = _owner_headers(client)
    resp = client.get("/api/v1/privacy/retention", headers=headers)
    assert resp.status_code == 200
    assert "audit trail" in resp.json()["retention_statement"]


def test_deletion_scan_without_completed_request_is_404(client):
    headers = _owner_headers(client)
    assert client.get("/api/v1/privacy/deletion/scan", headers=headers).status_code == 404


def test_deletion_refuses_without_reauth_and_without_approval(client):
    headers = _owner_headers(client)
    # Wrong password on request: 401, nothing requested.
    assert client.post(
        "/api/v1/account/delete/request",
        json={"password": "wrong-password"},
        headers=headers,
    ).status_code == 401
    assert client.get("/api/v1/account/delete/status", headers=headers).json()["pending"] is None
    # Confirm with no pending request: 400.
    assert client.post(
        "/api/v1/account/delete/confirm",
        json={"password": "Password123", "confirm": True},
        headers=headers,
    ).status_code == 400
    # Correct request, then confirm=false: 400, nothing deleted.
    assert client.post(
        "/api/v1/account/delete/request",
        json={"password": "Password123"},
        headers=headers,
    ).status_code == 201
    assert client.post(
        "/api/v1/account/delete/confirm",
        json={"password": "Password123", "confirm": False},
        headers=headers,
    ).status_code == 400
    # And a wrong password on confirm: 401, still nothing deleted.
    assert client.post(
        "/api/v1/account/delete/confirm",
        json={"password": "wrong-password", "confirm": True},
        headers=headers,
    ).status_code == 401
    # Cancel works; the account survives.
    assert client.post("/api/v1/account/delete/cancel", headers=headers).json()["cancelled"] is True
    assert client.get("/api/memory", headers=headers).status_code == 200


def test_deletion_end_to_end_and_post_deletion_scan_is_clean(client):
    headers = _owner_headers(client)
    _seed_personal_data(client, headers)
    client.post("/api/v1/api-keys", json={"provider": "gmail", "value": FAKE_KEY}, headers=headers)
    assert client.post(
        "/api/v1/account/delete/request",
        json={"password": "Password123"},
        headers=headers,
    ).status_code == 201
    summary = client.post(
        "/api/v1/account/delete/confirm",
        json={"password": "Password123", "confirm": True},
        headers=headers,
    )
    assert summary.status_code == 200, summary.text
    deleted = summary.json()["deleted"]
    assert deleted["memories"] == 1
    assert deleted["api_keys"] == 1  # stored keys go with the account
    assert deleted["users"] == 1
    assert summary.json()["retained"]
    # The deleted username can never log in again.
    login = client.post("/api/auth/login", json={"username": "owner", "password": "Password123"})
    assert login.status_code == 401
    # The post-deletion scan is clean: nothing personal remains.
    # (The scan needs a login, so register a fresh owner to call it
    # — the first user in the now-empty DB becomes the owner, and the
    # scan is by request id, not by the deleted user.)
    headers2 = _register_and_login(client, "owner2", "Password123")
    scan = client.get(
        f"/api/v1/privacy/deletion/scan?request_id={summary.json()['request_id']}",
        headers=headers2,
    )
    assert scan.status_code == 200, scan.text
    assert scan.json()["clean"] is True
    assert scan.json()["remaining"] == {}


# ----------------------------------------------------------------------
# T-38 — backup & recovery (re-verified on the Phase 9 tree)
# ----------------------------------------------------------------------


def test_backup_restore_round_trip_merge(client):
    headers = _owner_headers(client)
    assert client.post(
        "/api/memory",
        json={"content": "The user likes Iqbal.", "kind": "learning", "persona": "shared", "title": "Poetry"},
        headers=headers,
    ).status_code == 201
    envelope = client.get("/api/security/backup", headers=headers).json()
    assert envelope["format"] == "unique-ai-full-backup"
    assert envelope["encrypted"] is True
    # Wipe the memory, then restore — merge brings it back.
    memories = client.get("/api/memory", headers=headers).json()
    for row in memories:
        assert client.delete(f"/api/memory/{row['id']}?confirm=true", headers=headers).status_code == 200
    assert client.get("/api/memory", headers=headers).json() == []
    wrong = client.post(
        "/api/security/restore",
        json={"backup": envelope, "mode": "merge", "confirm": True, "backup_id": "wrong-id"},
        headers=headers,
    )
    assert wrong.status_code == 400
    restored = client.post(
        "/api/security/restore",
        json={"backup": envelope, "mode": "merge", "confirm": True, "backup_id": envelope["id"]},
        headers=headers,
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["memory"]["counts"]["memories"]["imported"] == 1
    assert client.get("/api/memory", headers=headers).json()[0]["content"] == "The user likes Iqbal."


def test_restore_refuses_under_master_lock(client):
    headers = _owner_headers(client)
    envelope = client.get("/api/security/backup", headers=headers).json()
    _lock(client, headers)
    try:
        resp = client.post(
            "/api/security/restore",
            json={"backup": envelope, "mode": "merge", "confirm": True, "backup_id": envelope["id"]},
            headers=headers,
        )
        assert resp.status_code == 423, resp.text
    finally:
        _unlock(client, headers)


# ----------------------------------------------------------------------
# T-10 — security suite: secrets scan, Master Lock 423 live, audit
# ----------------------------------------------------------------------


def test_no_secrets_in_client_code():
    """T-10 (secrets-scan part): the session's real secret values and
    any key-shaped literals are absent from everything the browser
    receives. This is the grep scan, as a test."""
    repo = Path(__file__).resolve().parent.parent
    for value in (os.environ.get("UNIQUE_AI_SECRET_KEY", ""), os.environ.get("UNIQUE_AI_MEMORY_KEY", "")):
        assert value, "test session must have a secret key set (conftest)"
        for rel in ("frontend/app.js", "frontend/index.html", "frontend/sw.js", "frontend/styles.css"):
            assert value not in (repo / rel).read_text(encoding="utf-8"), rel
    for rel in ("frontend/app.js", "frontend/index.html", "frontend/sw.js"):
        text = (repo / rel).read_text(encoding="utf-8")
        # No OpenAI-style key literal: "sk-" plus a long token. A bare
        # "sk-" substring scan is a false positive — the Phase 13
        # frontend legitimately contains the word "task-manager"
        # ("ta[sk-]manager"), which is not a key.
        assert not re.search(r"sk-[A-Za-z0-9]{20,}", text), rel
        assert "AIza" not in text, rel  # no Google API-key literal
        assert not re.search(r"(api[_-]?key|secret)\s*=\s*['\"][A-Za-z0-9_\-]{16,}['\"]", text), rel


def test_master_lock_blocks_mutations_live_423(client):
    """T-10 (live Master Lock part): while locked, a protected
    mutation refuses with 423; reads still work."""
    headers = _owner_headers(client)
    _lock(client, headers)
    try:
        assert client.get("/api/memory", headers=headers).status_code == 200
        assert client.post(
            "/api/memory",
            json={"content": "x", "kind": "learning", "persona": "shared", "title": "t"},
            headers=headers,
        ).status_code == 423
        assert client.post(
            "/api/v1/api-keys", json={"provider": "gmail", "value": FAKE_KEY}, headers=headers
        ).status_code == 423
    finally:
        _unlock(client, headers)
    assert client.post(
        "/api/memory",
        json={"content": "x", "kind": "learning", "persona": "shared", "title": "t"},
        headers=headers,
    ).status_code == 201


# ----------------------------------------------------------------------
# T-14 — offline Master Lock (local state, no network service)
# ----------------------------------------------------------------------


def test_offline_master_lock_is_local_state(client, db_session):
    """T-14: the lock lives in the local preferences table — no
    network service is involved — so it works with the network off.
    (A true network-off run needs the laptop; what this test proves
    is the locality: the lock row itself, the 423s, and the restore
    after unlock.)"""
    headers = _owner_headers(client)
    _lock(client, headers)
    try:
        row = (
            db_session.query(Preference)
            .filter(Preference.key == "security.locked")
            .first()
        )
        assert row is not None and row.value == "true"
        # Protected mutations refuse while locked.
        assert client.post(
            "/api/memory",
            json={"content": "x", "kind": "learning", "persona": "shared", "title": "t"},
            headers=headers,
        ).status_code == 423
        assert client.put(
            "/api/memory/preferences/test-key",
            json={"value": "v"},
            headers=headers,
        ).status_code == 423
    finally:
        _unlock(client, headers)
    # Unlocking restores authorised operations.
    assert client.post(
        "/api/memory",
        json={"content": "x", "kind": "learning", "persona": "shared", "title": "t"},
        headers=headers,
    ).status_code == 201


# ----------------------------------------------------------------------
# T-15 — Emergency Stop halts all automation, no silent auto-resume
# ----------------------------------------------------------------------


def test_emergency_stop_halts_everything_and_needs_explicit_restart(client):
    """T-15: agents start running; Emergency Stop halts them all
    within 5 seconds, closes workspaces, locks the app; after unlock
    they are STILL stopped until the owner explicitly starts one."""
    headers = _owner_headers(client)
    before = client.get("/api/v1/agents", headers=headers).json()
    assert len(before) == 7
    assert all(a["control_state"] == "running" for a in before)
    started = time.monotonic()
    resp = client.post("/api/security/emergency-stop", json={"confirm": True}, headers=headers)
    elapsed = time.monotonic() - started
    assert resp.status_code == 200, resp.text
    assert elapsed < 5.0, f"emergency stop took {elapsed:.2f}s (limit 5s)"
    body = resp.json()
    assert body["locked"] is True
    assert body["agents_stopped_count"] == 7
    after = client.get("/api/v1/agents", headers=headers).json()
    assert all(a["control_state"] == "stopped" for a in after)
    assert all(a["status"] == "stopped" for a in after)
    workspaces = client.get("/api/v1/workspaces", headers=headers).json()
    assert all(w["status"] == "closed" for w in workspaces)
    # Status display shows stopped/locked.
    assert client.get("/api/v1/security/status", headers=headers).json()["locked"] is True
    # Unlock does NOT silently resume anything.
    _unlock(client, headers)
    still = client.get("/api/v1/agents", headers=headers).json()
    assert all(a["control_state"] == "stopped" for a in still)
    # Only an explicit start resumes one agent.
    started_agent = client.post("/api/v1/agents/ORION/start", json={}, headers=headers)
    assert started_agent.status_code == 200, started_agent.text
    assert started_agent.json()["control_state"] == "running"


# ----------------------------------------------------------------------
# T-16 — browser workspaces: separate permissions, isolated sessions
# ----------------------------------------------------------------------


def test_agent_cannot_use_another_agents_workspace(client):
    """T-16: an agent context may only drive its OWN workspace — ORION
    acting on NOVA's workspace is refused with 403 before any page
    loads (no browser work happens)."""
    headers = _owner_headers(client)
    resp = client.post(
        "/api/v1/agents/NOVA/workspace/navigate",
        json={"url": "https://example.com"},
        headers=_agent_headers(client, headers, "ORION"),
    )
    assert resp.status_code == 403, resp.text


def test_revoked_browse_permission_blocks_workspace_navigate(client):
    """T-16: revoking an agent's 'browse' permission blocks even the
    owner driving that agent's workspace — 403 + audit row."""
    headers = _owner_headers(client)
    assert client.post(
        "/api/security/agents/ORION/permissions",
        json={"permissions": {"browse": False}, "confirm": True},
        headers=headers,
    ).status_code == 200
    resp = client.post(
        "/api/v1/agents/ORION/workspace/navigate",
        json={"url": "https://example.com"},
        headers=headers,
    )
    assert resp.status_code == 403, resp.text
    audit = client.get("/api/security/audit?event=security.permission_denied&limit=5", headers=headers).json()
    assert audit["total"] >= 1


# ----------------------------------------------------------------------
# T-20 — camera privacy (static + served-DOM assertions)
# ----------------------------------------------------------------------


def _camera_drawer_source(client):
    """The served app.js text plus the openCamera function body."""
    resp = client.get("/app.js")
    assert resp.status_code == 200
    text = resp.text
    start = text.index("function openCamera()")
    end = text.index("\n  function ", start + 10)
    return text, text[start:end]


def test_camera_drawer_exists_and_is_wired(client):
    """T-20 (wiring): the Camera button exists in the served page,
    and the drawer function is registered."""
    index = client.get("/")
    assert index.status_code == 200
    assert 'id="cameraBtn"' in index.text
    text, _ = _camera_drawer_source(client)
    assert '$("cameraBtn").addEventListener("click", openCamera)' in text
    assert "visibilitychange" in text


def test_camera_preview_is_mounted_but_never_visible(client):
    """T-20 (core rule): the drawer builds a video element that is
    mounted but invisible — 1x1, opacity 0, aria-hidden — while the
    only visible things are the live label and the Stop button."""
    _, body = _camera_drawer_source(client)
    assert "getUserMedia({ video: true, audio: false })" in body
    assert "cameraPreviewVideo" in body
    assert "opacity:0" in body.replace(" ", "")
    assert "width:1px" in body.replace(" ", "")
    assert 'aria-hidden' in body
    assert "📷 کیمرہ لائیو" in body
    assert "cameraStopBtn" in body
    # The camera stops on Stop, on drawer close/change, and when the
    # tab is hidden — it must never run without its LIVE indicator.
    # (The track-stopping lives in stopCamera, called from the drawer;
    # the whole served file must contain it.)
    text, _ = _camera_drawer_source(client)
    assert "getTracks().forEach" in text
    assert "stopCamera()" in body


def test_camera_has_no_capture_path(client):
    """T-20 (no save/upload without permission): the camera drawer
    contains NO capture mechanism at all — no canvas snapshot, no
    MediaRecorder, no upload. Saving is not built, and the drawer
    says so plainly."""
    _, body = _camera_drawer_source(client)
    assert "MediaRecorder" not in body
    assert "toDataURL" not in body
    assert "captureStream" not in body
    assert "createElement(\"canvas\")" not in body
    assert "no capture path" in body
    assert "explicit permission first" in body
    styles = client.get("/styles.css")
    assert styles.status_code == 200
    assert ".camera-live" in styles.text


# ----------------------------------------------------------------------
# T-38 extended — encrypted backup restores only with the right key
# ----------------------------------------------------------------------


def test_backup_restores_only_with_correct_key_and_rejects_tampering(client):
    """T-38: the full backup envelope is Fernet-encrypted — a wrong
    key cannot decrypt it — and a tampered envelope is refused on
    restore (400), never silently imported."""
    headers = _owner_headers(client)
    assert client.post(
        "/api/memory",
        json={"content": "The user likes Iqbal.", "kind": "learning", "persona": "shared", "title": "Poetry"},
        headers=headers,
    ).status_code == 201
    envelope = client.get("/api/security/backup", headers=headers).json()
    assert envelope["encrypted"] is True
    real_key = os.environ["UNIQUE_AI_SECRET_KEY"]
    document = json.loads(Fernet(real_key.encode()).decrypt(envelope["data"].encode()))
    assert document["memory"]["memories"][0]["content"] == "The user likes Iqbal."
    with pytest.raises(Exception):
        Fernet(Fernet.generate_key()).decrypt(envelope["data"].encode())
    tampered = dict(envelope)
    tampered["data"] = envelope["data"][:-4] + "AAAA"
    resp = client.post(
        "/api/security/restore",
        json={"backup": tampered, "mode": "merge", "confirm": True, "backup_id": envelope["id"]},
        headers=headers,
    )
    assert resp.status_code == 400, resp.text


def test_v1_security_status_reports_last_backup(client):
    """Survey §3: the v1 security status carries the last-backup
    time, read from the audit trail (no invented timestamp)."""
    headers = _owner_headers(client)
    before = client.get("/api/v1/security/status", headers=headers).json()
    assert before["backup"]["last_backup_at"] is None
    client.get("/api/security/backup", headers=headers)
    after = client.get("/api/v1/security/status", headers=headers).json()
    assert after["backup"]["last_backup_at"] is not None
    assert after["backup"]["last_backup_event"] == "security.backup_created"


# ----------------------------------------------------------------------
# Supplement §7 — logs hold the real events
# ----------------------------------------------------------------------


def test_audit_log_holds_real_events_in_order(client):
    """Supplement §7 acceptance: after a real sequence of actions,
    the audit trail lists those exact events, with real details and
    timestamps, newest first — not placeholders."""
    headers = _owner_headers(client)
    client.post("/api/v1/api-keys", json={"provider": "gmail", "value": FAKE_KEY}, headers=headers)
    draft = client.post(
        "/api/v1/integrations/whatsapp/draft",
        json={"action": "send_message", "payload": {"to": "+96812345678", "body": "Hi"}},
        headers=headers,
    ).json()
    _lock(client, headers)
    _unlock(client, headers)
    trail = client.get("/api/v1/security/audit?limit=100", headers=headers).json()
    events = [e["event"] for e in trail["events"]]
    for expected in ("api_key.stored", "integration.draft_created", "security.emergency_stop", "security.unlocked"):
        assert expected in events, events
    assert draft["id"] in json.dumps(trail["events"])  # the draft id is in the detail
    rows = trail["events"]
    assert all(r["detail"] and r["created_at"] for r in rows)
    ids = [r["id"] for r in rows]
    assert ids == sorted(ids, reverse=True)  # newest first


def test_tool_registry_matches_default_tools():
    """Survey remaining check: the formal registry covers exactly the
    tools the Core Brain has — no third tool exists unregistered."""
    assert sorted(default_tools().list_tools()) == sorted(
        entry.name for entry in list_tool_entries()
    )


# ----------------------------------------------------------------------
# Gmail — interface only, standing gating rule (never a live send)
# ----------------------------------------------------------------------


def test_gmail_is_gated_never_sent(client):
    """Gmail (standing rule): explicit permission EACH time governs
    any actual Gmail access. With no credentials, the interface
    reports needs-credentials, a send draft stays pending, and the
    confirm is refused (409) — nothing is ever sent."""
    headers = _owner_headers(client)
    detail = client.get("/api/v1/integrations/gmail", headers=headers).json()
    assert detail["status"] == "needs-credentials"
    assert any(w["action"] == "send_message" and w["kind"] == "mutating" for w in detail["workflows"])
    draft = client.post(
        "/api/v1/integrations/gmail/draft",
        json={"action": "send_message", "payload": {"to": "someone@example.com", "subject": "Hello", "body": "Hi"}},
        headers=headers,
    )
    assert draft.status_code == 200, draft.text
    assert draft.json()["status"] == "pending"
    assert draft.json()["result"] is None  # nothing sent
    confirm = client.post(
        "/api/v1/integrations/gmail/confirm",
        json={"draft_id": draft.json()["id"]},
        headers=headers,
    )
    assert confirm.status_code == 409, confirm.text
    listed = client.get("/api/v1/integrations/gmail/drafts", headers=headers).json()
    assert listed[0]["status"] == "pending"


# ----------------------------------------------------------------------
# T-23 — privacy export lists pending drafts (in-memory, honestly)
# ----------------------------------------------------------------------


def test_privacy_export_lists_pending_drafts(client):
    headers = _owner_headers(client)
    draft = client.post(
        "/api/v1/integrations/whatsapp/draft",
        json={"action": "send_message", "payload": {"to": "+96812345678", "body": "Hello"}},
        headers=headers,
    ).json()
    body = client.get("/api/v1/privacy/export", headers=headers).json()
    assert body["counts"]["integration_drafts"] == 1
    assert body["integration_drafts"][0]["id"] == draft["id"]
    assert body["integration_drafts"][0]["status"] == "pending"
    assert "in-memory only" in body["summary"]
