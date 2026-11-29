"""Integration tests (Master Plan 1, Phase 12, plan §11).

Covers: the eight-service registry, honest statuses (connected only
after a live probe succeeds — stubbed here, since no real credentials
exist in this VM), the draft → confirm flow (including the refusal
of a direct send and of a confirm without credentials), read
workflows, auth/owner gating, and that no credential value ever
appears in an API response.

No test touches a real account: live provider calls are stubbed at
the integration's ``_probe`` / ``_read`` / ``_mutate`` boundary, and
the no-credentials paths assert that no HTTP call is even attempted
(by stubbing ``httpx.Client`` to raise if constructed).
"""

from __future__ import annotations

import pytest

from integrations import (
    INTEGRATION_NAMES,
    IntegrationService,
    NeedsCredentialsError,
    build_registry,
)

ALL_ENV_VARS = (
    "WHATSAPP_ACCESS_TOKEN",
    "WHATSAPP_PHONE_NUMBER_ID",
    "FACEBOOK_ACCESS_TOKEN",
    "INSTAGRAM_ACCESS_TOKEN",
    "TIKTOK_ACCESS_TOKEN",
    "YOUTUBE_API_KEY",
    "YOUTUBE_ACCESS_TOKEN",
    "GMAIL_ACCESS_TOKEN",
    "GOOGLE_DRIVE_ACCESS_TOKEN",
    "GOOGLE_CALENDAR_ACCESS_TOKEN",
)


@pytest.fixture(autouse=True)
def _no_integration_credentials(monkeypatch):
    for var in ALL_ENV_VARS:
        monkeypatch.delenv(var, raising=False)


def _register_and_login(client, username="owner", password="Password123"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


def _guest_headers(client):
    # The first registered account is the owner, so register the owner
    # first — otherwise "guest" would itself become the owner.
    _register_and_login(client, "owner")
    return _register_and_login(client, "guest")


# --- registry ----------------------------------------------------------


def test_registry_has_all_eight_in_order():
    registry = build_registry()
    assert tuple(registry) == INTEGRATION_NAMES
    assert tuple(registry) == (
        "whatsapp", "facebook", "instagram", "tiktok",
        "youtube", "gmail", "drive", "calendar",
    )


def test_each_integration_declares_credentials_and_workflows():
    for name, integration in build_registry().items():
        assert integration.display_name
        assert integration.api_name
        assert integration.api_base.startswith("https://")
        assert integration.docs_url.startswith("https://")
        assert integration.required_credentials, name
        assert integration.workflows, name
        kinds = {w.kind for w in integration.workflows}
        assert kinds <= {"read", "mutating"}
        # Every mutating workflow must be reachable only via draft →
        # confirm: the base class exposes no direct-send method.
        assert not hasattr(integration, "send_direct")


def test_status_is_needs_credentials_without_credentials():
    service = IntegrationService()
    for detail in service.list_integrations():
        assert detail["status"] == "needs-credentials", detail["name"]
        assert detail["last_test"] is None
        for cred in detail["required_credentials"]:
            assert cred["configured"] is False


def test_test_connection_without_credentials_raises_and_makes_no_http_call(monkeypatch):
    import httpx

    def _boom(*args, **kwargs):
        raise AssertionError("no HTTP call may be attempted without credentials")

    monkeypatch.setattr(httpx, "Client", _boom)
    service = IntegrationService()
    for name in INTEGRATION_NAMES:
        with pytest.raises(NeedsCredentialsError):
            service.test(name)
        assert service.detail(name)["status"] in ("needs-credentials", "error")


def test_gmail_never_touches_a_real_account_without_credentials(monkeypatch):
    # The standing Gmail boundary: with no credentials the module
    # must fail before any network access, for every entry point.
    import httpx

    monkeypatch.setattr(
        httpx, "Client",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("Gmail must not be contacted")),
    )
    service = IntegrationService()
    with pytest.raises(NeedsCredentialsError):
        service.test("gmail")
    with pytest.raises(NeedsCredentialsError):
        service.execute_read("gmail", "search_messages", {"q": "test"})
    draft = service.create_draft(
        "gmail", "send_message",
        {"to": "someone@example.com", "subject": "hi", "body": "hello"}, owner_id=1,
    )
    with pytest.raises(NeedsCredentialsError):
        service.confirm_draft("gmail", draft.id, 1)
    assert service.get_draft(draft.id).status == "pending"


# --- stubbed live behaviour --------------------------------------------


def _stub_probe(monkeypatch, name, account):
    service = IntegrationService()
    integration = service.get(name)
    monkeypatch.setattr(integration, "_probe", lambda: account)
    return service, integration


def test_stubbed_probe_makes_status_connected(monkeypatch):
    service, _ = _stub_probe(
        monkeypatch, "facebook", {"id": "123", "name": "Test Page"}
    )
    monkeypatch.setenv("FACEBOOK_ACCESS_TOKEN", "fake-token-for-test-only")
    result = service.test("facebook")
    assert result["status"] == "connected"
    assert result["account"] == {"id": "123", "name": "Test Page"}
    assert service.detail("facebook")["status"] == "connected"


def test_failed_probe_makes_status_error(monkeypatch):
    from integrations.base import IntegrationError

    service = IntegrationService()
    integration = service.get("facebook")
    monkeypatch.setenv("FACEBOOK_ACCESS_TOKEN", "fake-token-for-test-only")
    monkeypatch.setattr(
        integration, "_probe",
        lambda: (_ for _ in ()).throw(IntegrationError("Facebook: provider returned HTTP 400: bad token")),
    )
    with pytest.raises(IntegrationError):
        service.test("facebook")
    detail = service.detail("facebook")
    assert detail["status"] == "error"
    assert "400" in detail["last_test"]["detail"]


def test_credentials_present_but_untested_is_not_connected(monkeypatch):
    service = IntegrationService()
    monkeypatch.setenv("FACEBOOK_ACCESS_TOKEN", "fake-token-for-test-only")
    assert service.detail("facebook")["status"] == "not-connected"


def test_no_credential_value_ever_appears_in_status_output(monkeypatch):
    service, _ = _stub_probe(monkeypatch, "facebook", {"id": "123", "name": "X"})
    monkeypatch.setenv("FACEBOOK_ACCESS_TOKEN", "SECRET-TOKEN-VALUE-123")
    result = service.test("facebook")
    assert "SECRET-TOKEN-VALUE-123" not in str(result)
    assert "SECRET-TOKEN-VALUE-123" not in str(service.detail("facebook"))


# --- draft → confirm ------------------------------------------------------


def test_draft_then_confirm_executes_with_stubbed_provider(monkeypatch):
    service = IntegrationService()
    integration = service.get("whatsapp")
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "fake")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "12345")
    monkeypatch.setattr(
        integration, "_mutate",
        lambda action, payload: {"messages": [{"id": "wamid.test"}]},
    )
    draft = service.create_draft(
        "whatsapp", "send_message",
        {"to": "+96812345678", "body": "hello"}, owner_id=1,
    )
    assert draft.status == "pending"
    confirmed = service.confirm_draft("whatsapp", draft.id, 1)
    assert confirmed.status == "executed"
    assert confirmed.result == {"messages": [{"id": "wamid.test"}]}
    # A draft cannot be confirmed twice.
    from integrations.service import DraftNotPending

    with pytest.raises(DraftNotPending):
        service.confirm_draft("whatsapp", draft.id, 1)


def test_confirm_without_credentials_refuses_and_keeps_draft_pending():
    service = IntegrationService()
    draft = service.create_draft(
        "whatsapp", "send_message",
        {"to": "+96812345678", "body": "hello"}, owner_id=1,
    )
    with pytest.raises(NeedsCredentialsError):
        service.confirm_draft("whatsapp", draft.id, 1)
    assert service.get_draft(draft.id).status == "pending"


def test_confirm_unknown_draft_and_wrong_integration():
    from integrations.service import DraftNotFound

    service = IntegrationService()
    with pytest.raises(DraftNotFound):
        service.confirm_draft("whatsapp", "no-such-draft", 1)
    draft = service.create_draft(
        "facebook", "publish_post", {"message": "hi"}, owner_id=1
    )
    with pytest.raises(DraftNotFound):
        service.confirm_draft("whatsapp", draft.id, 1)


def test_draft_validates_payload_before_storing():
    service = IntegrationService()
    with pytest.raises(ValueError):
        service.create_draft("whatsapp", "send_message", {"to": "not-a-number", "body": "hi"}, owner_id=1)
    with pytest.raises(ValueError):
        service.create_draft("whatsapp", "send_message", {"to": "+96812345678", "body": ""}, owner_id=1)
    with pytest.raises(ValueError):
        service.create_draft("calendar", "create_event", {"summary": "x"}, owner_id=1)


def test_unavailable_workflows_are_refused_not_faked():
    from integrations.base import UnsupportedActionError

    service = IntegrationService()
    with pytest.raises(UnsupportedActionError):
        service.create_draft("youtube", "publish_video", {"title": "x"}, owner_id=1)
    with pytest.raises(UnsupportedActionError):
        service.create_draft("tiktok", "publish_video", {"title": "x"}, owner_id=1)
    with pytest.raises(UnsupportedActionError):
        service.create_draft("gmail", "search_messages", {"q": "x"}, owner_id=1)


def test_read_workflow_executes_with_stubbed_provider(monkeypatch):
    service = IntegrationService()
    integration = service.get("youtube")
    monkeypatch.setenv("YOUTUBE_API_KEY", "fake-key")
    monkeypatch.setattr(
        integration, "_read",
        lambda action, params: {"items": [{"id": "v1"}]},
    )
    assert service.execute_read("youtube", "search", {"q": "muscat"}) == {"items": [{"id": "v1"}]}


def test_read_without_credentials_refuses():
    service = IntegrationService()
    with pytest.raises(NeedsCredentialsError):
        service.execute_read("drive", "list_files", {})


# --- API ------------------------------------------------------------------


def test_api_list_all_eight_needs_credentials(client):
    headers = _owner_headers(client)
    response = client.get("/api/integrations", headers=headers)
    assert response.status_code == 200
    names = [entry["name"] for entry in response.json()]
    assert names == list(INTEGRATION_NAMES)
    assert all(entry["status"] == "needs-credentials" for entry in response.json())
    assert all("Connected" not in str(entry["status"]) for entry in response.json())


def test_api_requires_auth_and_owner(client):
    assert client.get("/api/integrations").status_code == 401
    assert client.get("/api/integrations/gmail").status_code == 401
    guest = _guest_headers(client)
    assert client.get("/api/integrations", headers=guest).status_code == 403
    assert client.post("/api/integrations/gmail/test", headers=guest).status_code == 403


def test_api_unknown_integration_404(client):
    headers = _owner_headers(client)
    assert client.get("/api/integrations/nope", headers=headers).status_code == 404
    assert client.post("/api/integrations/nope/test", headers=headers).status_code == 404
    assert client.post(
        "/api/integrations/nope/draft", headers=headers,
        json={"action": "send_message", "payload": {}},
    ).status_code == 404


def test_api_test_without_credentials_is_honest_409(client):
    headers = _owner_headers(client)
    for name in INTEGRATION_NAMES:
        response = client.post(f"/api/integrations/{name}/test", headers=headers)
        assert response.status_code == 409, (name, response.text)
        assert "needs credentials" in response.json()["detail"].lower()
        assert response.json()["detail"].count("fake") == 0
    # And the list still shows needs-credentials, never connected.
    listed = client.get("/api/integrations", headers=headers).json()
    assert all(entry["status"] == "needs-credentials" for entry in listed)


def test_api_draft_confirm_flow_end_to_end_stubbed(client, monkeypatch):
    headers = _owner_headers(client)
    service = client.app.state.integration_service
    integration = service.get("calendar")
    monkeypatch.setenv("GOOGLE_CALENDAR_ACCESS_TOKEN", "fake")
    monkeypatch.setattr(
        integration, "_mutate",
        lambda action, payload: {"id": "evt-1", "summary": payload["summary"]},
    )
    draft = client.post(
        "/api/integrations/calendar/draft", headers=headers,
        json={"action": "create_event", "payload": {
            "summary": "Test event",
            "start": "2026-12-01T09:00:00+04:00",
            "end": "2026-12-01T10:00:00+04:00",
        }},
    )
    assert draft.status_code == 200, draft.text
    body = draft.json()
    assert body["status"] == "pending"
    assert body["requires_confirmation"] is True
    draft_id = body["id"]
    confirmed = client.post(
        "/api/integrations/calendar/confirm", headers=headers,
        json={"draft_id": draft_id},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "executed"
    assert confirmed.json()["result"] == {"id": "evt-1", "summary": "Test event"}
    # Second confirm is refused.
    again = client.post(
        "/api/integrations/calendar/confirm", headers=headers,
        json={"draft_id": draft_id},
    )
    assert again.status_code == 409


def test_api_no_direct_send_endpoint_exists(client):
    # There is deliberately no POST /send, /publish or /execute route:
    # a mutating action without a draft has nowhere to go.
    headers = _owner_headers(client)
    for path in (
        "/api/integrations/whatsapp/send",
        "/api/integrations/facebook/publish",
        "/api/integrations/whatsapp/execute",
        "/api/integrations/gmail/send",
    ):
        assert client.post(path, headers=headers, json={}).status_code == 404


def test_api_confirm_without_credentials_is_409_and_draft_survives(client):
    headers = _owner_headers(client)
    draft = client.post(
        "/api/integrations/whatsapp/draft", headers=headers,
        json={"action": "send_message", "payload": {"to": "+96812345678", "body": "hi"}},
    )
    assert draft.status_code == 200
    draft_id = draft.json()["id"]
    response = client.post(
        "/api/integrations/whatsapp/confirm", headers=headers,
        json={"draft_id": draft_id},
    )
    assert response.status_code == 409
    drafts = client.get("/api/integrations/whatsapp/drafts", headers=headers)
    assert drafts.status_code == 200
    assert drafts.json()[0]["status"] == "pending"


def test_api_draft_bad_action_and_bad_payload_are_400(client):
    headers = _owner_headers(client)
    assert client.post(
        "/api/integrations/whatsapp/draft", headers=headers,
        json={"action": "nope", "payload": {}},
    ).status_code == 400
    assert client.post(
        "/api/integrations/whatsapp/draft", headers=headers,
        json={"action": "send_message", "payload": {"to": "x", "body": ""}},
    ).status_code == 400
    # Read-only workflows cannot be drafted.
    assert client.post(
        "/api/integrations/youtube/draft", headers=headers,
        json={"action": "search", "payload": {"q": "x"}},
    ).status_code == 400
    # Unavailable publish workflows cannot be drafted.
    assert client.post(
        "/api/integrations/youtube/draft", headers=headers,
        json={"action": "publish_video", "payload": {"title": "x"}},
    ).status_code == 400


def test_api_read_without_credentials_is_409(client):
    headers = _owner_headers(client)
    response = client.post(
        "/api/integrations/drive/read", headers=headers,
        json={"action": "list_files", "params": {}},
    )
    assert response.status_code == 409


def test_api_draft_and_confirm_are_audited(client):
    headers = _owner_headers(client)
    client.post(
        "/api/integrations/facebook/draft", headers=headers,
        json={"action": "publish_post", "payload": {"message": "hello"}},
    )
    activity = client.get("/api/system/activity?limit=20", headers=headers)
    assert activity.status_code == 200
    events = [entry["event"] for entry in activity.json()]
    assert "integration.draft_created" in events


# --- dashboard --------------------------------------------------------------


def test_dashboard_mentions_integrations(client):
    index = client.get("/")
    assert index.status_code == 200
    assert "integrationsBtn" in index.text
    assert "Integrations" in index.text
    js = client.get("/app.js")
    assert js.status_code == 200
    assert "/api/integrations" in js.text
    assert "/draft" in js.text
    assert "/confirm" in js.text
