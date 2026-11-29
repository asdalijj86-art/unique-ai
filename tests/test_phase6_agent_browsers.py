"""Master Plan 2 v3, Phase 6 tests — per-agent live browser workspaces
(v3 §6).

Covers the 39-test matrix items for this phase:
- T-5 — seven distinct agents with separate live browser workspaces
  (distinct profile dirs, separate sessions).
- T-6 — cooperation: one agent shares its live results with another.
- T-7 — Controller web steps carry REAL live workspace results in
  the combined answer.
Plus the v1 surface itself: read page, fill form (submit needs
confirm), download, upload + attach, multi-step workflows, and the
400/401/403/404/423 negatives.

The workspaces under test are the REUSED Plan 1 manager
(``browser/manager.py``) extended with the Phase 6 capabilities —
this file proves the extension + the v1 wiring, not a second
implementation. Live-browser tests run real headless Chromium in
this VM (real page loads, real Wikipedia search, real PNG
screenshots); form/download/attach tests run against a tiny local
HTTP server on 127.0.0.1 so no external site is needed for them.
"""

from __future__ import annotations

import http.server
import socket
import threading
import urllib.parse

import pytest

# ---------------------------------------------------------------------------
# Fixtures / helpers (same pattern as tests/test_workspaces_api.py)
# ---------------------------------------------------------------------------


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


def _agent_headers(headers, agent):
    return {**headers, "X-Agent-Name": agent}


_V1 = "/api/v1/agents/{agent}/workspace"


def _v1(agent, action=""):
    base = _V1.format(agent=agent)
    return base + ("/" + action if action else "")


# ---------------------------------------------------------------------------
# Local HTTP server: form page, submit target, download, file input
# ---------------------------------------------------------------------------

_DOWNLOAD_BYTES = b"phase6-download-bytes\nsecond line\n"


class _Phase6Handler(http.server.BaseHTTPRequestHandler):
    """Serves /form, /submitted, /file.txt and /attach on loopback."""

    def do_GET(self):  # noqa: N802 - stdlib name
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/form":
            body = (
                "<html><head><title>Test form</title></head><body>"
                '<form id="f" action="/submitted" method="get">'
                '<input id="name" name="name" type="text">'
                '<input id="city" name="city" type="text">'
                '<button id="go" type="submit">Go</button>'
                "</form>"
                '<button id="show" type="button" '
                "onclick=\"document.getElementById('out').textContent="
                "'name='+document.getElementById('name').value"
                "+' city='+document.getElementById('city').value\">"
                "Show</button>"
                '<div id="out"></div>'
                "</body></html>"
            )
            self._send(200, body.encode(), "text/html")
        elif parsed.path == "/submitted":
            query = urllib.parse.parse_qs(parsed.query)
            name = query.get("name", [""])[0]
            city = query.get("city", [""])[0]
            body = (
                "<html><head><title>Submitted</title></head><body>"
                f"<h1>Submitted: name={name} city={city}</h1>"
                "</body></html>"
            )
            self._send(200, body.encode(), "text/html")
        elif parsed.path == "/file.txt":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header(
                "Content-Disposition", 'attachment; filename="notes.txt"'
            )
            self.send_header("Content-Length", str(len(_DOWNLOAD_BYTES)))
            self.end_headers()
            self.wfile.write(_DOWNLOAD_BYTES)
        elif parsed.path == "/attach":
            body = (
                "<html><head><title>Attach file</title></head><body>"
                '<input id="up" type="file">'
                '<div id="chosen"></div>'
                "<script>document.getElementById('up').addEventListener"
                "('change', function(){ document.getElementById('chosen')"
                ".textContent='chosen: '+this.files[0].name; });</script>"
                "</body></html>"
            )
            self._send(200, body.encode(), "text/html")
        else:
            self._send(404, b"not found", "text/plain")

    def _send(self, code, data, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # silence the test server
        pass


@pytest.fixture()
def local_server():
    """A loopback HTTP server with form/download/attach pages."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), _Phase6Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()


# ---------------------------------------------------------------------------
# T-5 — v1 list/get: seven distinct workspaces, separate sessions
# ---------------------------------------------------------------------------


def test_v1_list_workspaces_seven_distinct(client, tmp_path):
    headers = _owner_headers(client)
    response = client.get("/api/v1/workspaces", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert [w["agent"] for w in body] == [
        "ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS",
    ]
    assert all(w["status"] == "closed" for w in body)
    profile_dirs = [w["profile_dir"] for w in body]
    assert len(set(profile_dirs)) == 7
    assert all(
        d.startswith(str(tmp_path / "workspaces")) for d in profile_dirs
    )
    assert all(d.endswith("/" + w["agent"]) for d, w in zip(profile_dirs, body))
    # Phase 6 state fields are present (bounded, empty before use).
    for w in body:
        assert w["shared_results"] == []
        assert w["downloads"] == []
        assert w["uploads"] == []
        assert w["last_read"] == {}


def test_v1_get_one_workspace(client):
    headers = _owner_headers(client)
    response = client.get(_v1("NOVA"), headers=headers)
    assert response.status_code == 200
    assert response.json()["agent"] == "NOVA"
    assert response.json()["status"] == "closed"


def test_v1_workspaces_are_separate_sessions(client):
    """NOVA opens a page; ORION's workspace stays closed — sessions
    never leak between agents."""
    headers = _owner_headers(client)
    response = client.post(
        _v1("NOVA", "navigate"),
        json={"url": "https://example.com"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    orion = client.get(_v1("ORION"), headers=headers).json()
    assert orion["status"] == "closed"
    assert orion["current_url"] == ""
    nova = client.get(_v1("NOVA"), headers=headers).json()
    assert nova["status"] == "ready"
    assert nova["current_url"] == "https://example.com/"


# ---------------------------------------------------------------------------
# Negatives: 401 / 403 / 404 / 400 / 423 + agent-context cross-agent 403
# ---------------------------------------------------------------------------


def test_v1_workspace_endpoints_require_auth(client):
    base = _v1("NOVA")
    assert client.get("/api/v1/workspaces").status_code == 401
    assert client.get(base).status_code == 401
    assert client.post(base + "/navigate", json={"url": "https://example.com"}).status_code == 401
    assert client.post(base + "/search", json={"query": "test"}).status_code == 401
    assert client.post(base + "/read").status_code == 401
    assert client.post(base + "/fill", json={"fields": [{"selector": "#x", "value": "y"}]}).status_code == 401
    assert client.post(base + "/download", json={"url": "https://example.com/f"}).status_code == 401
    assert client.post(base + "/attach", json={"selector": "#up", "filename": "f.txt"}).status_code == 401
    assert client.post(base + "/workflow", json={"steps": [{"action": "read"}]}).status_code == 401
    assert client.post(base + "/share", json={"to_agent": "ORION"}).status_code == 401
    assert client.get(base + "/screenshot").status_code == 401
    assert client.post(base + "/close").status_code == 401
    assert client.post("/api/v1/workspaces/close-all", json={"confirm": True}).status_code == 401


def test_v1_workspace_endpoints_are_owner_only(client):
    _owner_headers(client)
    guest = _guest_headers(client)
    base = _v1("NOVA")
    assert client.get("/api/v1/workspaces", headers=guest).status_code == 403
    assert client.get(base, headers=guest).status_code == 403
    assert client.post(base + "/navigate", json={"url": "https://example.com"}, headers=guest).status_code == 403
    assert client.post(base + "/search", json={"query": "test"}, headers=guest).status_code == 403
    assert client.post(base + "/read", headers=guest).status_code == 403
    assert client.post(base + "/fill", json={"fields": [{"selector": "#x", "value": "y"}]}, headers=guest).status_code == 403
    assert client.post(base + "/download", json={"url": "https://example.com/f"}, headers=guest).status_code == 403
    assert client.post(base + "/workflow", json={"steps": [{"action": "read"}]}, headers=guest).status_code == 403
    assert client.post(base + "/share", json={"to_agent": "ORION"}, headers=guest).status_code == 403
    assert client.get(base + "/screenshot", headers=guest).status_code == 403
    assert client.post(base + "/close", headers=guest).status_code == 403
    assert client.post("/api/v1/workspaces/close-all", json={"confirm": True}, headers=guest).status_code == 403


def test_v1_unknown_agent_is_404(client):
    headers = _owner_headers(client)
    for path, kwargs in (
        (_v1("DANIAL"), {}),
        (_v1("DANIAL", "navigate"), {"json": {"url": "https://example.com"}}),
        (_v1("DANIAL", "search"), {"json": {"query": "x"}}),
        (_v1("DANIAL", "read"), {}),
        (_v1("DANIAL", "fill"), {"json": {"fields": [{"selector": "#x", "value": "y"}]}}),
        (_v1("DANIAL", "download"), {"json": {"url": "https://example.com/f"}}),
        (_v1("DANIAL", "attach"), {"json": {"selector": "#up", "filename": "f.txt"}}),
        (_v1("DANIAL", "workflow"), {"json": {"steps": [{"action": "read"}]}}),
        (_v1("DANIAL", "share"), {"json": {"to_agent": "ORION"}}),
        (_v1("DANIAL", "screenshot"), {}),
        (_v1("DANIAL", "close"), {}),
    ):
        method = "get" if path.endswith(("workspace", "screenshot")) or "/workspace" in path and path.endswith("workspace") else "post"
        response = getattr(client, method)(path, headers=headers, **kwargs)
        assert response.status_code == 404, (path, response.text)


def test_v1_bad_input_is_400(client):
    headers = _owner_headers(client)
    base = _v1("NOVA")
    for bad in ({}, {"url": ""}, {"url": "example.com"}, {"url": "ftp://x/y"}):
        assert client.post(base + "/navigate", json=bad, headers=headers).status_code == 400, bad
    for bad in ({}, {"query": ""}, {"query": "test", "engine": "google"}):
        assert client.post(base + "/search", json=bad, headers=headers).status_code == 400, bad
    for bad in (
        {},
        {"fields": []},
        {"fields": [{"selector": "", "value": "y"}]},
        # Submit without confirm is a 400, never a silent submit.
        {"fields": [{"selector": "#x", "value": "y"}], "submit_selector": "#go"},
    ):
        assert client.post(base + "/fill", json=bad, headers=headers).status_code == 400, bad
    for bad in ({}, {"url": ""}, {"url": "example.com"}, {"url": "ftp://x/y"}):
        assert client.post(base + "/download", json=bad, headers=headers).status_code == 400, bad
    for bad in ({}, {"steps": []}, {"steps": [{"action": "teleport"}]}, {"steps": [{"action": ""}]}):
        assert client.post(base + "/workflow", json=bad, headers=headers).status_code == 400, bad
    # Attach of a file that was never uploaded is a 400.
    assert client.post(
        base + "/attach",
        json={"selector": "#up", "filename": "never-uploaded.txt"},
        headers=headers,
    ).status_code == 400
    # Share to an unknown agent is a 404.
    assert client.post(
        base + "/share", json={"to_agent": "DANIAL"}, headers=headers
    ).status_code == 404
    # Share to self is a 400.
    assert client.post(
        base + "/share", json={"to_agent": "NOVA"}, headers=headers
    ).status_code == 400
    # Close-all without confirm is a 400.
    assert client.post(
        "/api/v1/workspaces/close-all", json={}, headers=headers
    ).status_code == 400
    assert client.post(
        "/api/v1/workspaces/close-all", json={"confirm": False}, headers=headers
    ).status_code == 400


def test_v1_mutations_are_423_under_master_lock(client):
    headers = _owner_headers(client)
    assert client.post(
        "/api/security/emergency-stop", json={"confirm": True}, headers=headers
    ).status_code == 200
    base = _v1("NOVA")
    assert client.post(base + "/navigate", json={"url": "https://example.com"}, headers=headers).status_code == 423
    assert client.post(base + "/read", headers=headers).status_code == 423
    assert client.post(base + "/fill", json={"fields": [{"selector": "#x", "value": "y"}]}, headers=headers).status_code == 423
    assert client.post(base + "/download", json={"url": "https://example.com/f"}, headers=headers).status_code == 423
    assert client.post(base + "/workflow", json={"steps": [{"action": "read"}]}, headers=headers).status_code == 423
    assert client.post(base + "/share", json={"to_agent": "ORION"}, headers=headers).status_code == 423
    assert client.post(base + "/close", headers=headers).status_code == 423
    assert client.post("/api/v1/workspaces/close-all", json={"confirm": True}, headers=headers).status_code == 423
    # Reads still work while locked.
    assert client.get("/api/v1/workspaces", headers=headers).status_code == 200
    assert client.get(base, headers=headers).status_code == 200
    assert client.post(
        "/api/security/unlock", json={"confirm": True}, headers=headers
    ).status_code == 200


def test_v1_agent_context_may_only_drive_its_own_workspace(client):
    """T-5 separation on the v1 surface: an agent context driving
    ANOTHER agent's workspace is 403 on every browse action; driving
    its OWN workspace works."""
    headers = _owner_headers(client)
    nova_as = _agent_headers(headers, "NOVA")
    orion_base = _v1("ORION")
    assert client.post(orion_base + "/navigate", json={"url": "https://example.com"}, headers=nova_as).status_code == 403
    assert client.post(orion_base + "/search", json={"query": "test"}, headers=nova_as).status_code == 403
    assert client.post(orion_base + "/read", headers=nova_as).status_code == 403
    assert client.post(orion_base + "/fill", json={"fields": [{"selector": "#x", "value": "y"}]}, headers=nova_as).status_code == 403
    assert client.post(orion_base + "/download", json={"url": "https://example.com/f"}, headers=nova_as).status_code == 403
    assert client.post(orion_base + "/share", json={"to_agent": "ATLAS"}, headers=nova_as).status_code == 403
    # Its OWN workspace is fine.
    own = client.post(
        _v1("NOVA", "navigate"),
        json={"url": "https://example.com"},
        headers=nova_as,
    )
    assert own.status_code == 200, own.text
    assert own.json()["status"] == "ready"


# ---------------------------------------------------------------------------
# Live: navigate / read / Wikipedia search / screenshot / close
# ---------------------------------------------------------------------------


def test_v1_navigate_and_read_example_com_live(client):
    """Live round-trip: NOVA's real browser loads example.com and the
    read returns the page's REAL visible text."""
    headers = _owner_headers(client)
    response = client.post(
        _v1("NOVA", "navigate"),
        json={"url": "https://example.com"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["current_title"] == "Example Domain"
    read = client.post(_v1("NOVA", "read"), headers=headers)
    assert read.status_code == 200
    body = read.json()
    assert body["agent"] == "NOVA"
    assert body["title"] == "Example Domain"
    assert body["url"] == "https://example.com/"
    # Real visible text of the page as served here (the served
    # example.com carries no <h1> in the DOM on this network — the
    # title is "Example Domain" but the visible text starts with the
    # paragraph below it; the read reports what is really there).
    assert "This domain is for use in documentation examples" in body["text"]
    assert "Learn more" in body["text"]
    # The read is recorded on the workspace status.
    state = client.get(_v1("NOVA"), headers=headers).json()
    assert state["last_read"]["title"] == "Example Domain"
    assert "This domain is for use in documentation examples" in state["last_read"]["text"]


def test_v1_search_wikipedia_live_stores_task_row(client, db_session):
    """Live round-trip: ORION's own workspace searches Wikipedia and
    the real result titles/URLs land on ORION's agent task row."""
    from database.models import AgentTask

    headers = _owner_headers(client)
    response = client.post(
        _v1("ORION", "search"),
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


def test_v1_screenshot_live_is_a_real_png_and_close(client):
    headers = _owner_headers(client)
    client.post(
        _v1("PIXEL", "navigate"),
        json={"url": "https://example.com"},
        headers=headers,
    )
    response = client.get(_v1("PIXEL", "screenshot"), headers=headers)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(response.content) > 5000
    state = client.get(_v1("PIXEL"), headers=headers).json()
    assert state["screenshot_count"] == 1
    closed = client.post(_v1("PIXEL", "close"), headers=headers)
    assert closed.status_code == 200
    assert closed.json()["status"] == "closed"
    assert closed.json()["tabs"] == []


# ---------------------------------------------------------------------------
# Fill form against the local server (submit needs confirm)
# ---------------------------------------------------------------------------


def test_v1_fill_form_local_server_submit_needs_confirm(client, local_server):
    headers = _owner_headers(client)
    base = _v1("ATLAS")
    assert client.post(
        base + "/navigate", json={"url": local_server + "/form"}, headers=headers
    ).status_code == 200
    # Fill without submitting: values land in the fields, nothing posts.
    filled = client.post(
        base + "/fill",
        json={"fields": [
            {"selector": "#name", "value": "Adeel"},
            {"selector": "#city", "value": "Muscat"},
        ]},
        headers=headers,
    )
    assert filled.status_code == 200, filled.text
    assert filled.json()["filled"] == 2
    assert filled.json()["submitted"] is False
    # Prove the values really landed: click #show (a button that
    # copies the field values into the page) and read the page.
    shown = client.post(
        base + "/fill",
        json={"fields": [{"selector": "#name", "value": "Adeel"}],
              "submit_selector": "#show", "confirm": True},
        headers=headers,
    )
    assert shown.status_code == 200
    assert shown.json()["submitted"] is True
    read = client.post(base + "/read", headers=headers).json()
    assert "name=Adeel city=Muscat" in read["text"]
    # Submit with confirm: the form posts and the result page shows
    # the submitted values.
    submitted = client.post(
        base + "/fill",
        json={"fields": [{"selector": "#name", "value": "Adeel"},
                         {"selector": "#city", "value": "Muscat"}],
              "submit_selector": "#go", "confirm": True},
        headers=headers,
    )
    assert submitted.status_code == 200
    assert submitted.json()["submitted"] is True
    read = client.post(base + "/read", headers=headers).json()
    assert "Submitted: name=Adeel city=Muscat" in read["text"]
    assert read["url"].startswith(local_server + "/submitted")


def test_v1_fill_unknown_selector_is_502(client, local_server):
    """A field that does not exist on the page is an honest browser
    failure (502), not a silent success."""
    headers = _owner_headers(client)
    base = _v1("ATLAS")
    client.post(
        base + "/navigate", json={"url": local_server + "/form"}, headers=headers
    )
    response = client.post(
        base + "/fill",
        json={"fields": [{"selector": "#no-such-field", "value": "x"}]},
        headers=headers,
    )
    assert response.status_code == 502
    assert "no-such-field" in response.json()["detail"]


# ---------------------------------------------------------------------------
# Download from the local server / upload + attach
# ---------------------------------------------------------------------------


def test_v1_download_local_server_lands_in_downloads_dir(client, local_server, tmp_path):
    headers = _owner_headers(client)
    base = _v1("NOVA")
    response = client.post(
        base + "/download",
        json={"url": local_server + "/file.txt"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "notes.txt"
    assert body["size_bytes"] == len(_DOWNLOAD_BYTES)
    on_disk = tmp_path / "workspaces" / "NOVA" / "downloads" / "notes.txt"
    assert on_disk.is_file()
    assert on_disk.read_bytes() == _DOWNLOAD_BYTES
    state = client.get(base, headers=headers).json()
    assert "notes.txt" in state["downloads"]


def test_v1_upload_then_attach_to_file_input(client, local_server, tmp_path):
    """Multipart upload into NOVA's uploads dir, then attach to the
    file input on the local page — the page itself reports the
    attached file's name."""
    headers = _owner_headers(client)
    base = _v1("NOVA")
    uploaded = client.post(
        base + "/upload",
        files={"file": ("hello.txt", b"hello phase6", "text/plain")},
        headers=headers,
    )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["filename"] == "hello.txt"
    assert uploaded.json()["size_bytes"] == 12
    on_disk = tmp_path / "workspaces" / "NOVA" / "uploads" / "hello.txt"
    assert on_disk.is_file()
    assert on_disk.read_bytes() == b"hello phase6"
    state = client.get(base, headers=headers).json()
    assert "hello.txt" in state["uploads"]
    # Attach it to the file input and read the page's own report.
    assert client.post(
        base + "/navigate", json={"url": local_server + "/attach"}, headers=headers
    ).status_code == 200
    attached = client.post(
        base + "/attach",
        json={"selector": "#up", "filename": "hello.txt"},
        headers=headers,
    )
    assert attached.status_code == 200, attached.text
    assert attached.json()["filename"] == "hello.txt"
    assert attached.json()["size_bytes"] == 12
    read = client.post(base + "/read", headers=headers).json()
    assert "chosen: hello.txt" in read["text"]


def test_v1_upload_rejects_bad_name_and_oversize(client):
    headers = _owner_headers(client)
    base = _v1("NOVA")
    # Path traversal in the filename is a 400, never a write outside
    # the agent's uploads directory.
    assert client.post(
        base + "/upload",
        files={"file": ("../evil.txt", b"x", "text/plain")},
        headers=headers,
    ).status_code == 400
    assert client.post(
        base + "/upload",
        files={"file": ("/abs/path.txt", b"x", "text/plain")},
        headers=headers,
    ).status_code == 400
    # Over 10 MB is a 400.
    assert client.post(
        base + "/upload",
        files={"file": ("big.bin", b"x" * (10 * 1024 * 1024 + 1), "application/octet-stream")},
        headers=headers,
    ).status_code == 400


# ---------------------------------------------------------------------------
# Workflows: success with per-step outcomes, honest stop on failure
# ---------------------------------------------------------------------------


def test_v1_workflow_navigate_read_screenshot(client):
    headers = _owner_headers(client)
    response = client.post(
        _v1("QUANTUM", "workflow"),
        json={"steps": [
            {"action": "navigate", "url": "https://example.com"},
            {"action": "read"},
            {"action": "screenshot"},
        ]},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "done"
    assert body["completed"] == 3
    assert body["failed_step"] is None
    assert body["error"] is None
    actions = [step["action"] for step in body["steps"]]
    assert actions == ["navigate", "read", "screenshot"]
    assert all(step["status"] == "ok" for step in body["steps"])
    assert body["steps"][0]["current_title"] == "Example Domain"
    assert "This domain is for use in documentation examples" in body["steps"][1]["text"]
    assert body["steps"][2]["size_bytes"] > 5000


def test_v1_workflow_stops_honestly_on_first_failure(client, local_server):
    """The second step (unreachable host) fails; the third step
    (read) is NOT run — the response names the step index + error."""
    headers = _owner_headers(client)
    response = client.post(
        _v1("QUANTUM", "workflow"),
        json={"steps": [
            {"action": "navigate", "url": local_server + "/form"},
            {"action": "navigate", "url": "http://127.0.0.1:9/"},
            {"action": "read"},
        ]},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "failed"
    assert body["failed_step"] == 1
    assert body["completed"] == 1
    assert body["error"]
    assert len(body["steps"]) == 2
    assert body["steps"][0]["status"] == "ok"
    assert body["steps"][1]["status"] == "failed"
    assert "127.0.0.1:9" in body["steps"][1]["error"]


def test_v1_workflow_with_search_and_fill_steps(client, local_server):
    """A workflow may mix search and fill steps (fill without submit
    here — no confirm is passed, so nothing posts)."""
    headers = _owner_headers(client)
    response = client.post(
        _v1("CHRONOS", "workflow"),
        json={"steps": [
            {"action": "navigate", "url": local_server + "/form"},
            {"action": "fill", "fields": [
                {"selector": "#name", "value": "Adeel"},
                {"selector": "#city", "value": "Muscat"},
            ]},
            {"action": "search", "query": "quantum biology", "engine": "wikipedia"},
        ]},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "done", body
    assert body["completed"] == 3
    assert body["steps"][1]["filled"] == 2
    assert body["steps"][1]["submitted"] is False
    assert body["steps"][2]["engine"] == "wikipedia"
    assert body["steps"][2]["result_count"] >= 1


# ---------------------------------------------------------------------------
# T-6 — share results between agents
# ---------------------------------------------------------------------------


def test_v1_share_nova_to_orion(client):
    """T-6: NOVA's live search results arrive in ORION's workspace
    as shared_results (from_agent + results); NOVA keeps its own."""
    headers = _owner_headers(client)
    searched = client.post(
        _v1("NOVA", "search"),
        json={"query": "photosynthetic quantum coherence", "engine": "wikipedia"},
        headers=headers,
    )
    assert searched.status_code == 200
    assert searched.json()["result_count"] >= 3
    shared = client.post(
        _v1("NOVA", "share"),
        json={"to_agent": "ORION", "note": "for the report"},
        headers=headers,
    )
    assert shared.status_code == 200, shared.text
    body = shared.json()
    assert body["agent"] == "ORION"
    assert body["from_agent"] == "NOVA"
    assert body["shared_results_count"] == 1
    orion = client.get(_v1("ORION"), headers=headers).json()
    assert len(orion["shared_results"]) == 1
    entry = orion["shared_results"][0]
    assert entry["from_agent"] == "NOVA"
    assert entry["note"] == "for the report"
    assert entry["results_engine"] == "wikipedia"
    titles = [r["title"] for r in entry["results"]]
    assert "Quantum biology" in titles
    assert all(r["url"].startswith("https://en.wikipedia.org/wiki/") for r in entry["results"])
    # The source keeps its own results.
    nova = client.get(_v1("NOVA"), headers=headers).json()
    assert nova["result_count"] >= 3
    assert nova["shared_results"] == []


# ---------------------------------------------------------------------------
# T-7 — Controller web steps carry REAL live workspace results
# ---------------------------------------------------------------------------


def test_v1_controller_web_step_carries_real_workspace_results(client):
    """T-7: a Controller task with a web step (mock-provider brain +
    real workspace) carries a real wikipedia.org URL from the
    agent's live workspace search in its combined answer."""
    headers = _owner_headers(client)
    response = client.post(
        "/api/v1/controller/tasks",
        json={"request": "search the web for quantum biology"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "done", body
    assert len(body["subtasks"]) == 1
    assert body["subtasks"][0]["agent_name"] == "NOVA"
    assert body["subtasks"][0]["status"] == "done"
    assert "Live web results (via NOVA workspace" in body["subtasks"][0]["result"]
    # A REAL wikipedia.org URL from the agent's live workspace search
    # (the query is the step title "search the web for quantum
    # biology", so the returned articles are the search's own real
    # matches for those words — the check is the real URL, not a
    # guessed title).
    assert "https://en.wikipedia.org/wiki/" in body["combined_answer"]
    assert body["verification"]["verified"] is True


# ---------------------------------------------------------------------------
# Close-all on the v1 surface
# ---------------------------------------------------------------------------


def test_v1_close_all_requires_confirm_and_closes(client):
    headers = _owner_headers(client)
    client.post(
        _v1("NOVA", "navigate"),
        json={"url": "https://example.com"},
        headers=headers,
    )
    client.post(
        _v1("ORION", "navigate"),
        json={"url": "https://example.com"},
        headers=headers,
    )
    assert client.post(
        "/api/v1/workspaces/close-all", json={}, headers=headers
    ).status_code == 400
    response = client.post(
        "/api/v1/workspaces/close-all", json={"confirm": True}, headers=headers
    )
    assert response.status_code == 200
    assert response.json()["count"] == 2
    assert set(response.json()["closed"]) == {"NOVA", "ORION"}
    listed = client.get("/api/v1/workspaces", headers=headers).json()
    assert all(w["status"] == "closed" for w in listed)
    # Closing when nothing is open is still a clean 200.
    again = client.post(
        "/api/v1/workspaces/close-all", json={"confirm": True}, headers=headers
    )
    assert again.status_code == 200
    assert again.json() == {"closed": [], "count": 0}
