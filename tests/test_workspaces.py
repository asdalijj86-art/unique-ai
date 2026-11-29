"""Seven live browser workspace tests (Master Plan 1, Phase 8, plan §5).

Covers: the workspace manager (one independent persistent Chromium
context per agent, real page loads, real searches, real PNG
screenshots, honest login/CAPTCHA states, close + reopen) and the
NOVA/ORION wiring in AgentService (web tasks through the agent's own
workspace, real result titles/URLs stored on the task row).

Real-browser tests run headless Chromium in this VM. They need the
network: this VM's egress is an authenticated MITM proxy, so the
manager starts its loopback relay automatically (see
``browser/egress_relay.py``). General search engines bot-block this
egress IP, so the default-chain test asserts the HONEST outcome
(real results, or ``challenge_detected`` with none fabricated), while
the Wikipedia-engine test asserts real results end to end.
"""

from __future__ import annotations

import http.server
import socket
import threading

import pytest

from agents.roster import AGENT_NAMES, UnknownAgentError
from agents.service import AgentService, AgentValidationError
from browser.manager import (
    WorkspaceError,
    WorkspaceManager,
    WorkspaceValidationError,
)
from core_brain.brain import CoreBrain
from core_brain.providers.mock import MockProvider
from database.models import AgentTask, User


@pytest.fixture()
def manager(tmp_path):
    """A manager whose profiles live in a throwaway directory."""
    instance = WorkspaceManager(base_dir=str(tmp_path / "workspaces"))
    yield instance
    instance.shutdown()


def test_chromium_executable_override_from_env(monkeypatch, tmp_path):
    """Phase 14 (laptop fit): UNIQUE_AI_CHROMIUM_EXECUTABLE lets the
    owner run workspaces in the system Chromium instead of Playwright's
    bundled one (~858 MB saved). Constructor-only check — no browser
    is launched here. Unset means Playwright's Chromium, as before."""
    monkeypatch.setenv("UNIQUE_AI_CHROMIUM_EXECUTABLE", "/usr/bin/google-chrome")
    manager = WorkspaceManager(base_dir=str(tmp_path / "workspaces"))
    try:
        assert manager._chromium_executable == "/usr/bin/google-chrome"
    finally:
        manager.shutdown()
    monkeypatch.delenv("UNIQUE_AI_CHROMIUM_EXECUTABLE", raising=False)
    manager2 = WorkspaceManager(base_dir=str(tmp_path / "workspaces2"))
    try:
        assert manager2._chromium_executable is None
    finally:
        manager2.shutdown()


def _make_user(db_session, username="owner"):
    user = User(username=username, password_hash="x", is_owner=True)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _mock_brain():
    return CoreBrain(providers=[MockProvider()], sleep_fn=lambda s: None)


class _StubWorkspaceManager:
    """A fake workspace manager with canned outcomes (service tests)."""

    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = []

    def search(self, agent, query, engine=None):
        self.calls.append((agent, query, engine))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return dict(self.outcome)


# --- Manager: roster + profiles --------------------------------------------


def test_all_seven_workspaces_listed_with_separate_profiles(manager, tmp_path):
    """All 7 agents, each with its own profile directory under the base
    dir. Listing never launches a browser."""
    workspaces = manager.list_workspaces()
    assert [w["agent"] for w in workspaces] == list(AGENT_NAMES)
    assert all(w["status"] == "closed" for w in workspaces)
    profile_dirs = [w["profile_dir"] for w in workspaces]
    assert len(set(profile_dirs)) == 7
    assert all(d.startswith(str(tmp_path / "workspaces")) for d in profile_dirs)


def test_unknown_agent_raises(manager):
    with pytest.raises(UnknownAgentError):
        manager.status("DANIAL")
    with pytest.raises(UnknownAgentError):
        manager.navigate("DANIAL", "https://example.com")
    with pytest.raises(UnknownAgentError):
        manager.search("DANIAL", "test")
    with pytest.raises(UnknownAgentError):
        manager.screenshot("DANIAL")


def test_navigate_rejects_bad_urls(manager):
    for bad_url in ("", "   ", "example.com", "ftp://example.com/x", "javascript:alert(1)"):
        with pytest.raises(WorkspaceValidationError):
            manager.navigate("NOVA", bad_url)
    with pytest.raises(WorkspaceValidationError):
        manager.search("NOVA", "")
    with pytest.raises(WorkspaceValidationError):
        manager.search("NOVA", "ok", engine="google")


# --- Manager: real browsing -------------------------------------------------


def test_navigate_example_com_loads_real_title(manager):
    """A real page load: example.com's real title, URL recorded."""
    state = manager.navigate("NOVA", "https://example.com")
    assert state["agent"] == "NOVA"
    assert state["status"] == "ready"
    assert state["current_title"] == "Example Domain"
    assert state["current_url"] == "https://example.com/"
    assert state["tabs"] and state["tabs"][0]["url"] == "https://example.com/"
    assert state["logs"]


def test_navigate_unreachable_host_is_an_honest_error(manager):
    """An unreachable host is an error state with a message — never a
    faked title or a silent success."""
    with pytest.raises(WorkspaceError):
        manager.navigate("NOVA", "http://127.0.0.1:9/")
    state = manager.status("NOVA")
    assert state["status"] == "error"
    assert state["last_error"]
    assert state["current_title"] == ""


def test_search_wikipedia_returns_real_results(manager):
    """A real search through the real browser: Wikipedia returns real
    titles/URLs for the query — nothing fabricated."""
    outcome = manager.search(
        "NOVA", "photosynthetic quantum coherence", engine="wikipedia"
    )
    assert outcome["status"] == "ready"
    assert outcome["engine"] == "wikipedia"
    assert outcome["result_count"] >= 3
    titles = [entry["title"] for entry in outcome["results"]]
    assert "Quantum biology" in titles
    assert all(
        entry["url"].startswith("https://en.wikipedia.org/wiki/")
        for entry in outcome["results"]
    )
    state = manager.status("NOVA")
    assert state["searches"][-1]["query"] == "photosynthetic quantum coherence"
    assert state["searches"][-1]["status"] == "done"
    assert state["results"] == outcome["results"]


def test_search_default_chain_is_honest(manager):
    """The default chain (DuckDuckGo → Bing → Wikipedia) either returns
    real results or honestly reports the block. In this VM the general
    engines bot-block the egress IP, so the usual outcome is real
    Wikipedia results; either way no result is ever fabricated."""
    outcome = manager.search("ORION", "python programming")
    assert outcome["status"] in ("ready", "challenge_detected")
    if outcome["status"] == "ready":
        assert outcome["result_count"] >= 1
        assert all(
            entry["title"] and entry["url"].startswith("http")
            for entry in outcome["results"]
        )
    else:
        assert outcome["results"] == []
        assert outcome["result_count"] == 0
    state = manager.status("ORION")
    assert state["searches"][-1]["query"] == "python programming"


def test_screenshot_is_a_real_png(manager):
    """A real PNG of the rendered page: PNG magic + non-trivial size."""
    manager.navigate("PIXEL", "https://example.com")
    png = manager.screenshot("PIXEL")
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(png) > 5000
    assert manager.status("PIXEL")["screenshot_count"] == 1


def test_workspaces_are_independent(manager):
    """Two agents browse different pages at the same time, each in its
    own context, with its own title and its own profile directory."""
    nova = manager.navigate("NOVA", "https://example.com")
    orion = manager.navigate("ORION", "https://example.org")
    assert nova["current_title"] == "Example Domain"
    assert orion["current_title"] == "Example Domain"
    assert nova["current_url"] == "https://example.com/"
    assert orion["current_url"] == "https://example.org/"
    assert nova["profile_dir"] != orion["profile_dir"]
    assert manager.status("NOVA")["tabs"][0]["url"] == "https://example.com/"
    assert manager.status("ORION")["tabs"][0]["url"] == "https://example.org/"


def test_close_and_reopen_keeps_profile(manager, tmp_path):
    """Closing drops the context; reopening resumes the same profile
    directory and works again."""
    manager.navigate("ATLAS", "https://example.com")
    closed = manager.close("ATLAS")
    assert closed["status"] == "closed"
    assert closed["tabs"] == []
    assert closed["current_url"] == ""
    profile_dir = tmp_path / "workspaces" / "ATLAS"
    assert profile_dir.is_dir()
    reopened = manager.navigate("ATLAS", "https://example.com")
    assert reopened["status"] == "ready"
    assert reopened["current_title"] == "Example Domain"


# --- Manager: honest login / challenge states -------------------------------


class _GateHandler(http.server.BaseHTTPRequestHandler):
    """Serves a login page and a CAPTCHA page on loopback."""

    def do_GET(self):  # noqa: N802 - stdlib name
        if self.path == "/login":
            body = (
                "<html><head><title>Sign in</title></head><body>"
                "<h1>Sign in to continue</h1></body></html>"
            )
        else:
            body = (
                "<html><head><title>Verify</title></head><body>"
                "<h1>Please verify you are human</h1></body></html>"
            )
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # silence the test server
        pass


@pytest.fixture()
def gate_server():
    """A loopback HTTP server with /login and /challenge pages."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), _GateHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()


def test_gate_detection_login_and_challenge(manager, gate_server):
    """A sign-in page reports login_required; a CAPTCHA page reports
    challenge_detected — both with the URL, neither bypassed."""
    login_state = manager.navigate("NOVA", f"{gate_server}/login")
    assert login_state["status"] == "login_required"
    assert login_state["current_url"] == f"{gate_server}/login"
    challenge_state = manager.navigate("ORION", f"{gate_server}/challenge")
    assert challenge_state["status"] == "challenge_detected"
    assert challenge_state["current_url"] == f"{gate_server}/challenge"


# --- AgentService wiring: NOVA / ORION web tasks ----------------------------


def test_run_web_search_stores_real_results_on_task_row(db_session):
    """NOVA's web task runs through its own workspace and the real
    result titles/URLs land on the agent task row."""
    user = _make_user(db_session)
    stub = _StubWorkspaceManager(
        {
            "agent": "NOVA",
            "query": "python programming",
            "engine": "wikipedia",
            "status": "ready",
            "results": [
                {
                    "title": "Python (programming language)",
                    "url": "https://en.wikipedia.org/wiki/Python_(programming_language)",
                },
                {
                    "title": "Quantum biology",
                    "url": "https://en.wikipedia.org/wiki/Quantum_biology",
                },
            ],
            "result_count": 2,
            "current_url": "https://en.wikipedia.org/",
            "current_title": "Search results",
        }
    )
    service = AgentService(
        db_session, user.id, brain=_mock_brain(), workspace_manager=stub
    )
    row = service.run_web_search("NOVA", "python programming")
    assert stub.calls == [("NOVA", "python programming", None)]
    assert row.agent_name == "NOVA"
    assert row.status == "done"
    assert "Python (programming language)" in row.result
    assert "https://en.wikipedia.org/wiki/Python_(programming_language)" in row.result
    assert "Quantum biology" in row.result
    assert "capability=web_search" in row.payload
    stored = db_session.query(AgentTask).filter_by(id=row.id).one()
    assert stored.status == "done"
    assert "Quantum biology" in stored.result


def test_run_web_search_challenge_is_a_failed_row_not_a_fake(db_session):
    """A blocked engine is a failed row naming the block — never
    fabricated titles."""
    user = _make_user(db_session)
    stub = _StubWorkspaceManager(
        {
            "agent": "ORION",
            "query": "python programming",
            "engine": "duckduckgo",
            "status": "challenge_detected",
            "results": [],
            "result_count": 0,
            "current_url": "https://html.duckduckgo.com/html/?q=python+programming",
            "current_title": "",
        }
    )
    service = AgentService(
        db_session, user.id, brain=_mock_brain(), workspace_manager=stub
    )
    row = service.run_web_search("ORION", "python programming")
    assert row.status == "failed"
    assert "challenge_detected" in row.result
    assert "No results fabricated" in row.result


def test_run_web_search_without_a_workspace_manager_is_an_error(db_session):
    """Without a workspace manager there is no live search to run —
    a clear error, not a pretended search."""
    user = _make_user(db_session)
    service = AgentService(db_session, user.id, brain=_mock_brain())
    with pytest.raises(AgentValidationError, match="No browser workspace"):
        service.run_web_search("NOVA", "python programming")
    with pytest.raises(AgentValidationError):
        service.run_web_search("NOVA", "")


def test_create_web_task_appends_live_results(db_session):
    """An agent web task still gets the brain's answer first, with the
    real workspace results appended — under the agent's own name."""
    user = _make_user(db_session)
    stub = _StubWorkspaceManager(
        {
            "agent": "NOVA",
            "query": "What is the capital of France?",
            "engine": "wikipedia",
            "status": "ready",
            "results": [
                {"title": "Paris", "url": "https://en.wikipedia.org/wiki/Paris"}
            ],
            "result_count": 1,
            "current_url": "https://en.wikipedia.org/",
            "current_title": "Search results",
        }
    )
    service = AgentService(
        db_session, user.id, brain=_mock_brain(), workspace_manager=stub
    )
    row = service.create_task(
        "NOVA", "What is the capital of France?", capability="web_search"
    )
    assert row.status == "done"
    assert "Paris" in row.result  # brain answer, first
    assert "Live web results (via NOVA workspace" in row.result
    assert "https://en.wikipedia.org/wiki/Paris" in row.result


def test_create_non_web_task_does_not_touch_the_workspace(db_session):
    """Only web_search / research tasks use the workspace — a coding
    task never opens a browser."""
    user = _make_user(db_session)
    stub = _StubWorkspaceManager(
        {
            "agent": "NEXUS",
            "query": "x",
            "engine": "wikipedia",
            "status": "ready",
            "results": [{"title": "x", "url": "https://example.com/"}],
            "result_count": 1,
            "current_url": "",
            "current_title": "",
        }
    )
    service = AgentService(
        db_session, user.id, brain=_mock_brain(), workspace_manager=stub
    )
    row = service.create_task("NEXUS", "write python code", capability="coding")
    assert row.status == "done"
    assert stub.calls == []
    assert "Live web results" not in row.result
