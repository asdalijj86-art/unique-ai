"""HTTP wiring tests for the Phase 13 lip-sync endpoint + mute mapping.

Covers the coordinator-added wiring in ``backend/main.py`` (re-audit
List 2 items 8 + 76):
- POST /api/voice/synthesize-with-lipsync (and the /api/v1 mirror):
  401/403, 400 validation, muted reply (no provider call, empty
  audio + empty visemes, expression still returned), stubbed-provider
  reply (audio + visemes + expression), all-providers-down is a 502.
- POST /api/voice/settings ``muted`` mapping: persists, round-trips
  in the response, rejects a non-bool with 400.

No live provider is ever called: the unmuted happy path stubs
``TTSService.synthesize`` exactly like ``tests/test_voice.py`` does.
"""

from __future__ import annotations

import base64

from voice.errors import TTSError
from voice.tts import TTSService


def _register_and_login(client, username="owner", password="Password123"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


def _guest_headers(client):
    _register_and_login(client, "owner")
    return _register_and_login(client, "guest", "Password123")


def test_lipsync_auth_and_validation(client):
    url = "/api/voice/synthesize-with-lipsync"
    assert client.post(url, json={"text": "hello"}).status_code == 401
    assert client.post("/api/v1/voice/synthesize-with-lipsync", json={"text": "hello"}).status_code == 401
    guest = _guest_headers(client)
    assert client.post(url, json={"text": "hello"}, headers=guest).status_code == 403
    owner = _owner_headers(client)
    assert client.post(url, json={"text": "   "}, headers=owner).status_code == 400
    assert client.post(url, json={"text": "hello", "persona": "danial"}, headers=owner).status_code == 400
    assert client.post(url, json={"text": "hello", "emotion": "not-an-emotion"}, headers=owner).status_code == 400


def test_lipsync_settings_muted_mapping(client):
    owner = _owner_headers(client)
    # Nothing to change at all is still a 400.
    assert client.post(
        "/api/voice/settings", json={"persona": "unica"}, headers=owner
    ).status_code == 400
    # A string is not a bool — 400, never a silent coercion to True.
    assert client.post(
        "/api/voice/settings", json={"persona": "unica", "muted": "yes"}, headers=owner
    ).status_code == 400
    # Mute persists and round-trips in the response.
    resp = client.post(
        "/api/voice/settings", json={"persona": "unica", "muted": True}, headers=owner
    )
    assert resp.status_code == 200
    assert resp.json()["muted"] is True
    # Unmute again.
    resp = client.post(
        "/api/voice/settings", json={"persona": "unica", "muted": False}, headers=owner
    )
    assert resp.status_code == 200
    assert resp.json()["muted"] is False


def test_lipsync_muted_reply_has_no_audio_but_has_expression(client):
    owner = _owner_headers(client)
    assert client.post(
        "/api/voice/settings", json={"persona": "unica", "muted": True}, headers=owner
    ).status_code == 200
    resp = client.post(
        "/api/voice/synthesize-with-lipsync",
        json={"text": "hello", "persona": "unica"},
        headers=owner,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["muted"] is True
    assert body["provider"] is None
    assert body["audio_base64"] == ""
    assert body["visemes"] == []
    assert body["duration_s"] == 0.0
    assert isinstance(body["emotion"], str) and body["emotion"]
    assert isinstance(body["expression"], dict) and body["expression"]


def test_lipsync_with_stubbed_provider(client, monkeypatch):
    async def _fake_synth(self, settings, text):
        yield "edge-tts", "audio/mpeg", b"\xff\xfb" + b"\x00" * 100

    monkeypatch.setattr(TTSService, "synthesize", _fake_synth)
    owner = _owner_headers(client)
    resp = client.post(
        "/api/voice/synthesize-with-lipsync",
        json={"text": "hello world", "persona": "unica"},
        headers=owner,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["muted"] is False
    assert body["provider"] == "edge-tts"
    assert body["media_type"] == "audio/mpeg"
    assert base64.b64decode(body["audio_base64"])[:2] == b"\xff\xfb"
    assert body["visemes"], "stubbed reply must carry a viseme timeline"
    starts = [frame["start_s"] for frame in body["visemes"]]
    assert starts == sorted(starts), "viseme timeline must be monotonic"
    assert all("viseme" in frame and "word" in frame for frame in body["visemes"])
    assert body["duration_s"] > 0
    assert isinstance(body["emotion"], str) and body["emotion"]
    assert set(body["expression"]) == {
        "brow_raise", "brow_furrow", "eye_open", "smile",
        "mouth_open", "head_tilt", "head_nod",
    }


def test_lipsync_all_providers_down_is_502(client, monkeypatch):
    async def _failing_synth(self, settings, text):
        raise TTSError("All TTS providers failed: edge-tts (boom)")
        yield b""

    monkeypatch.setattr(TTSService, "synthesize", _failing_synth)
    owner = _owner_headers(client)
    resp = client.post(
        "/api/voice/synthesize-with-lipsync",
        json={"text": "hello"},
        headers=owner,
    )
    assert resp.status_code == 502
    assert "edge-tts" in resp.json()["detail"]


def test_lipsync_v1_mirror_with_stubbed_provider(client, monkeypatch):
    async def _fake_synth(self, settings, text):
        yield "edge-tts", "audio/mpeg", b"\xff\xfb" + b"\x00" * 100

    monkeypatch.setattr(TTSService, "synthesize", _fake_synth)
    owner = _owner_headers(client)
    resp = client.post(
        "/api/v1/voice/synthesize-with-lipsync",
        json={"text": "hello", "persona": "unique"},
        headers=owner,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "edge-tts"
    assert body["visemes"]
