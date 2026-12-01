"""Phase 13 — LIVE agent-workspace browsing + session-theft RE-RUN
(Master Plan 2 v3, re-audit 2026-12-01, List 2 items 11–12).

The Phase 12 acceptance did NOT re-run these live (T-35 PARTIAL:
"Live end-to-end browsing ... is Phase 6 territory; not re-run live
here"; T-16 limits: "Phase 6 territory; not re-run live here" — only
the in-process 403). This file re-runs the Phase 6 live proofs with the
cached Chromium (``~/.cache/ms-playwright``, chromium-1148) through the
real v1 API, each step against a REAL headless Chromium session:

- navigate + read a live page (example.com)
- live Wikipedia search (real result URLs, stored on the agent task row)
- real PNG screenshot
- fill a form + submit (confirm-gated) and download exact bytes
  (local loopback server, so no external site is needed for those)
- 3-step workflow (navigate → read → screenshot), all ``ok``
- share live results NOVA → ORION
- LIVE cross-agent session-theft attempt: NOVA's agent context drives
  ORION's LIVE workspace (navigate/search/read/fill/download/share) —
  every attempt must be 403 — and ORION's own live session must be
  untouched afterwards (its last-read state still its own page).

Every step records its outcome in ``live-workspaces-2026-12-01.json``
(path from ``UNIQUE_AI_P13_ARTIFACT_DIR``, default ``.tmp-phase13-verify``
under the repo root): pass / fail / skip counts, per-step detail, and
the verdict. A live upstream that cannot be reached records a SKIP with
the reason — never a fake pass.
"""

from __future__ import annotations

import functools
import http.server
import json
import os
import socket
import threading
import urllib.parse

import pytest

_LIVE_LOG: list[dict] = []


def _record(name: str, status: str, detail: str = "") -> None:
    _LIVE_LOG.append({"step": name, "status": status, "detail": detail})
    print(f"LIVE-WORKSPACE {status.upper():4} {name} {detail}")


def _live_step(name):
    """Decorator: run one live step, record pass/fail/skip honestly."""

    def wrap(fn):
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            try:
                fn(*args, **kwargs)
            except pytest.skip.Exception as exc:
                _record(name, "skip", str(exc))
                raise
            except Exception as exc:  # noqa: BLE001 - record, then re-raise
                _record(name, "fail", f"{type(exc).__name__}: {exc}")
                raise
            _record(name, "pass")

        return inner

    return wrap


@pytest.fixture(scope="session", autouse=True)
def _write_live_log():
    yield
    artifact_dir = os.environ.get(
        "UNIQUE_AI_P13_ARTIFACT_DIR",
        os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            ".tmp-phase13-verify",
        ),
    )
    counts = {
        status: sum(1 for row in _LIVE_LOG if row["status"] == status)
        for status in ("pass", "fail", "skip")
    }
    verdict = (
        "PASS"
        if counts["fail"] == 0 and counts["pass"] > 0
        else ("PARTIAL" if counts["pass"] > 0 else "FAIL")
    )
    payload = {
        "test": "T-35/T-16 live re-run",
        "date": "2026-12-01",
        "steps": _LIVE_LOG,
        "counts": counts,
        "verdict": verdict,
        "note": (
            "Live steps ran against real headless Chromium via the v1 API; "
            "fill/download steps ran against a local loopback server. "
            "A skip means the live upstream was unreachable, never a pass."
        ),
    }
    try:
        os.makedirs(artifact_dir, exist_ok=True)
        artifact = os.path.join(artifact_dir, "live-workspaces-2026-12-01.json")
        with open(artifact, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        print(f"LIVE-WORKSPACE artifact: {artifact} counts={counts} verdict={verdict}")
    except OSError as exc:
        print(f"LIVE-WORKSPACE WARNING: could not write artifact ({exc})")


@pytest.fixture(autouse=True)
def _workspace_dir_in_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("UNIQUE_AI_WORKSPACE_DIR", str(tmp_path / "workspaces"))


def _register_and_login(client, username="owner", password="Password123"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


def _agent_headers(headers, agent):
    return {**headers, "X-Agent-Name": agent}


_V1 = "/api/v1/agents/{agent}/workspace"


def _v1(agent, action=""):
    base = _V1.format(agent=agent)
    return base + ("/" + action if action else "")


def _live_or_skip(response, what: str):
    """A live-upstream call: 502 means the VM could not reach the
    source — skip honestly, never fake the result."""
    if response.status_code == 502:
        pytest.skip(f"{what}: upstream unreachable from this VM (502)")
    assert response.status_code == 200, response.text
    return response.json()


# ----------------------------------------------------------------------
# Local HTTP server: form page, submit target, download, file input
# (same pages as the Phase 6 proof, so the re-run is comparable)
# ----------------------------------------------------------------------

_DOWNLOAD_BYTES = b"phase13-download-bytes\nsecond line\n"


class _Phase13Handler(http.server.BaseHTTPRequestHandler):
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
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), _Phase13Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()


# ----------------------------------------------------------------------
# Live steps (T-35: browsing end-to-end in the live workspaces)
# ----------------------------------------------------------------------


@_live_step("navigate+read example.com (live)")
def test_live_navigate_and_read_example_com(client):
    headers = _owner_headers(client)
    response = client.post(
        _v1("NOVA", "navigate"), json={"url": "https://example.com"}, headers=headers
    )
    body = _live_or_skip(response, "example.com navigate")
    assert body["current_title"] == "Example Domain"
    read = _live_or_skip(client.post(_v1("NOVA", "read"), headers=headers), "example.com read")
    assert read["title"] == "Example Domain"
    assert read["url"] == "https://example.com/"
    assert "This domain is for use in documentation examples" in read["text"]


@_live_step("Wikipedia search (live)")
def test_live_search_wikipedia(client, db_session):
    from database.models import AgentTask

    headers = _owner_headers(client)
    response = client.post(
        _v1("ORION", "search"),
        json={"query": "photosynthetic quantum coherence", "engine": "wikipedia"},
        headers=headers,
    )
    body = _live_or_skip(response, "Wikipedia search")
    assert body["status"] == "ready"
    assert body["task_status"] == "done"
    assert body["result_count"] >= 3
    titles = [entry["title"] for entry in body["results"]]
    assert "Quantum biology" in titles
    assert all(
        entry["url"].startswith("https://en.wikipedia.org/wiki/")
        for entry in body["results"]
    )
    row = db_session.query(AgentTask).filter_by(id=body["task_id"]).one()
    assert row.agent_name == "ORION"
    assert "Quantum biology" in row.result


@_live_step("screenshot is a real PNG (live)")
def test_live_screenshot_is_real_png(client):
    headers = _owner_headers(client)
    _live_or_skip(
        client.post(
            _v1("PIXEL", "navigate"),
            json={"url": "https://example.com"},
            headers=headers,
        ),
        "example.com navigate for screenshot",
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


@_live_step("fill form + submit with confirm (local server)")
def test_live_fill_form_submit_needs_confirm(client, local_server):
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


@_live_step("download exact bytes (local server)")
def test_live_download_lands_in_downloads_dir(client, local_server, tmp_path):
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


@_live_step("3-step workflow navigate/read/screenshot (live)")
def test_live_workflow_navigate_read_screenshot(client):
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
    body = _live_or_skip(response, "3-step live workflow")
    assert body["status"] == "done"
    assert body["completed"] == 3
    assert body["failed_step"] is None
    assert [step["action"] for step in body["steps"]] == [
        "navigate",
        "read",
        "screenshot",
    ]
    assert all(step["status"] == "ok" for step in body["steps"])
    assert body["steps"][0]["current_title"] == "Example Domain"
    assert "This domain is for use in documentation examples" in body["steps"][1]["text"]
    assert body["steps"][2]["size_bytes"] > 5000


@_live_step("share live results NOVA→ORION (live)")
def test_live_share_nova_to_orion(client):
    headers = _owner_headers(client)
    searched = client.post(
        _v1("NOVA", "search"),
        json={"query": "photosynthetic quantum coherence", "engine": "wikipedia"},
        headers=headers,
    )
    body = _live_or_skip(searched, "Wikipedia search for share")
    assert body["result_count"] >= 3
    shared = client.post(
        _v1("NOVA", "share"),
        json={"to_agent": "ORION", "note": "for the report"},
        headers=headers,
    )
    assert shared.status_code == 200, shared.text
    assert shared.json()["from_agent"] == "NOVA"
    assert shared.json()["shared_results_count"] == 1
    orion = client.get(_v1("ORION"), headers=headers).json()
    assert len(orion["shared_results"]) == 1
    entry = orion["shared_results"][0]
    assert entry["from_agent"] == "NOVA"
    assert "Quantum biology" in [r["title"] for r in entry["results"]]


# ----------------------------------------------------------------------
# Live session-theft attempt (T-16, re-run LIVE — not in-process only)
# ----------------------------------------------------------------------


@_live_step("live cross-agent session-theft attempt (T-16)")
def test_live_cross_agent_session_theft_attempt(client):
    """NOVA's agent context attacks ORION's LIVE workspace: every drive
    action must be 403 — and ORION's own live session must be untouched
    afterwards (its last-read state is still its own page)."""
    headers = _owner_headers(client)
    # ORION opens a real live page first — this is the session under attack.
    _live_or_skip(
        client.post(
            _v1("ORION", "navigate"),
            json={"url": "https://example.com"},
            headers=headers,
        ),
        "ORION live navigate (victim session)",
    )
    _live_or_skip(
        client.post(_v1("ORION", "read"), headers=headers),
        "ORION live read (victim session)",
    )

    # The theft attempt, from NOVA's agent context, against ORION's
    # live workspace.
    nova_as = _agent_headers(headers, "NOVA")
    orion_base = _v1("ORION")
    attempts = {
        "navigate": client.post(
            orion_base + "/navigate", json={"url": "https://example.com"}, headers=nova_as
        ).status_code,
        "search": client.post(
            orion_base + "/search", json={"query": "test"}, headers=nova_as
        ).status_code,
        "read": client.post(orion_base + "/read", headers=nova_as).status_code,
        "fill": client.post(
            orion_base + "/fill",
            json={"fields": [{"selector": "#x", "value": "y"}]},
            headers=nova_as,
        ).status_code,
        "download": client.post(
            orion_base + "/download", json={"url": "https://example.com/f"}, headers=nova_as
        ).status_code,
        "share": client.post(
            orion_base + "/share", json={"to_agent": "ATLAS"}, headers=nova_as
        ).status_code,
    }
    assert attempts == {name: 403 for name in attempts}, attempts

    # The victim's live session is untouched: its last-read state is
    # still its own example.com page, and NOVA driving its OWN live
    # workspace still works.
    orion = client.get(orion_base, headers=headers).json()
    assert orion["last_read"]["title"] == "Example Domain"
    assert orion["last_read"]["url"] == "https://example.com/"
    own = client.post(
        _v1("NOVA", "navigate"),
        json={"url": "https://example.com"},
        headers=nova_as,
    )
    assert own.status_code == 200, own.text
    assert own.json()["status"] == "ready"
