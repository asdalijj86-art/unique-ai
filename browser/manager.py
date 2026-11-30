"""Seven independent live browser workspaces (Master Plan 1, Phase 8,
plan §5).

Every agent owns ONE persistent Chromium context with its own profile
directory (``<workspace_dir>/<AGENT>``), so cookies, logins and history
never leak between agents. The browser is REAL headless Chromium via
Playwright — a navigation really loads the page, a search really queries
a search engine, a screenshot is really the rendered page.

Threading — READ THIS
---------------------
Playwright's sync API must be used from a single thread. All Playwright
calls therefore run on one dedicated worker thread (a
``ThreadPoolExecutor(max_workers=1)``); public methods submit work to it
and wait for the result. The per-agent *state* (status, URLs, logs) is
plain data guarded by a lock, so status reads never block on the browser
thread.

Honest states (plan §5)
------------------------
- ``closed`` — no browser context (never opened, or closed).
- ``ready`` — context open, idle, last page loaded fine.
- ``navigating`` / ``searching`` — an operation is running right now.
- ``login_required`` — the loaded page asks for a sign-in.
- ``challenge_detected`` — the loaded page is a CAPTCHA / bot-check /
  bot-block page (e.g. DuckDuckGo's "anomaly" page, Brave's captcha).
- ``error`` — the last operation failed (timeout, DNS, unreachable
  host). The failure is recorded in ``last_error``; nothing is faked.

Logins, CAPTCHAs, MFA and rate limits are NEVER bypassed: when a page
needs them the workspace reports the state and the URL and stops there.

Search
------
``search()`` tries real search engines in order — DuckDuckGo HTML,
then Bing, then Wikipedia — and returns the first engine that yields
real result titles/URLs, labelled with the engine that produced them.
The order is deliberate: general web engines first; Wikipedia last
because it is the engine that demonstrably answers from restricted
networks (this VM's egress IP is bot-blocked by DuckDuckGo/Bing/Brave —
see ``documentation/workspaces.md``). A search that only meets block
pages returns ``challenge_detected`` with empty results — never
invented titles or URLs.

Network in this VM
------------------
This VM reaches the internet through an authenticated MITM egress
proxy. Chromium cannot authenticate to it directly (it waits for a
407; the proxy answers 403), so when the environment configures an
authenticated proxy the manager starts :class:`EgressRelay
<browser.egress_relay.EgressRelay>` (loopback only) and points
Chromium at it, and turns on ``ignore_https_errors`` ONLY in that
case — the proxy re-signs TLS with its own CA, which Chromium cannot
validate. On a normal network (no authenticated proxy) the relay is
never started and certificate validation stays on. See
``browser/egress_relay.py`` and ``documentation/workspaces.md``.

Phase 6 (Master Plan 2 v3, §6)
-------------------------------
On top of navigate/search/screenshot/close: ``read_page`` (visible
text, capped), ``fill_form`` (a form is submitted ONLY with
``confirm=True`` — a sensitive action needs owner approval),
``download_file`` / ``attach_file`` (per-agent ``downloads/`` and
``uploads/`` dirs under the profile dir), ``run_workflow`` (ordered
steps, stops honestly on the first failure), ``share_results``
(one agent's latest results + read summary into another agent's
``shared_results``, bounded to the last 5). State and ``to_dict``
carry the new bounded fields.
"""

from __future__ import annotations

import copy
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from agents.roster import AGENT_NAMES, normalize_agent_name
from browser.egress_relay import (
    EgressRelay,
    resolve_upstream_proxy,
    upstream_needs_relay,
)

_MAX_URL_CHARS = 2048
_MAX_QUERY_CHARS = 500
_MAX_RESULTS = 10
_MAX_LOG_ENTRIES = 200
_MAX_SEARCH_HISTORY = 20
# Phase 6 (Master Plan 2 v3, §6): read-page cap, sharing/download/upload bounds.
_MAX_READ_CHARS = 8000
_MAX_SHARED_RESULTS = 5
_MAX_DOWNLOADS = 20
_MAX_UPLOADS = 20
_MAX_LAST_READ_PREVIEW = 500

# Fragments that mark a page as a login gate (checked against the URL)
# or a bot challenge (checked against the URL, title and page text).
_LOGIN_URL_MARKERS = ("/login", "/signin", "sign-in", "accounts.google.com")
_CHALLENGE_MARKERS = (
    "captcha",
    "verify you are human",
    "verify you're human",
    "are you a robot",
    "unusual traffic",
    "verify your browser",
    "verifying your browser",
    "checking your browser",
    "attention required",
    "anomaly",
    "please verify",
    # DuckDuckGo's bot-block ("anomaly") page shows this text while
    # the word "anomaly" itself only appears in the page source.
    "if this persists",
    "anonymized error code",
)

# NOTE — do NOT set a proxy bypass list here. An explicitly-set
# bypass list does not bypass loopback in this Chromium build
# (verified 2026-11-29: with an explicit list the loopback request
# went through the proxy and failed; without it the same request
# loaded directly — and Playwright always adds
# ``--proxy-bypass-list=<-loopback>`` itself when a proxy is given,
# which has the same non-bypassing effect). Loopback is instead
# handled inside the egress relay, which connects to loopback
# targets directly — see ``browser/egress_relay.py``. So the proxy
# dicts below carry no ``bypass`` key on purpose.

# engine -> (search URL template, result-link selector)
_SEARCH_ENGINES: dict[str, tuple[str, str]] = {
    "duckduckgo": (
        "https://html.duckduckgo.com/html/?q={query}",
        "a.result__a",
    ),
    "bing": (
        "https://www.bing.com/search?q={query}",
        "li.b_algo h2 a",
    ),
    "wikipedia": (
        # fulltext=1 forces the results list even when the query has
        # an exact article match (without it Wikipedia 302-redirects
        # to the article, which aborts through this VM's MITM proxy).
        "https://en.wikipedia.org/w/index.php?search={query}"
        "&title=Special%3ASearch&fulltext=1&ns0=1",
        ".mw-search-result-heading a",
    ),
}
_SEARCH_CHAIN = ("duckduckgo", "bing", "wikipedia")


class WorkspaceError(ValueError):
    """A workspace operation failed (message is safe to show)."""


class WorkspaceValidationError(WorkspaceError):
    """The caller's input is invalid (bad URL, empty query…)."""


# Master Plan 2 v3, Phase 8 (§14, T-35): the Side Browser runs in a
# dedicated "user" workspace — its own persistent Chromium profile,
# isolated from all seven agents (T-16: no agent can use the user's
# session, and the user workspace never shares cookies with an agent).
# ``list_workspaces`` still returns exactly the seven agents; the user
# workspace is addressed only through the side-browser surface.
USER_WORKSPACE_NAME = "USER"


def normalize_workspace_name(name: str | None) -> str:
    """An agent name, or ``USER`` for the side browser's own workspace."""
    if isinstance(name, str) and name.strip().upper() == USER_WORKSPACE_NAME:
        return USER_WORKSPACE_NAME
    return normalize_agent_name(name)


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _default_base_dir() -> Path:
    override = os.environ.get("UNIQUE_AI_WORKSPACE_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".unique-ai" / "workspaces"


def _is_http_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _decode_duckduckgo_url(href: str) -> str:
    """DuckDuckGo result links are redirects (``/l/?uddg=<real URL>``);
    unwrap them to the real destination. Other links pass through."""
    try:
        parsed = urlparse(href)
    except ValueError:
        return href
    if "duckduckgo.com" in (parsed.netloc or "") and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg", [None])[0]
        if target:
            return unquote(target)
    return href


def _default_chromium_executable() -> str | None:
    """Optional system Chromium for workspaces (Phase 14, laptop fit).

    When ``UNIQUE_AI_CHROMIUM_EXECUTABLE`` names a Chromium/Chrome
    binary, workspaces run in it instead of Playwright's bundled
    Chromium — saving ~858 MB on a tight disk (his Chromebook Linux
    container). Unset (default) keeps Playwright's own Chromium.
    """
    override = os.environ.get("UNIQUE_AI_CHROMIUM_EXECUTABLE", "").strip()
    return override or None


class WorkspaceManager:
    """Owns the seven per-agent browser workspaces."""

    def __init__(
        self,
        base_dir: str | Path | None = None,
        headless: bool = True,
        navigation_timeout_ms: int = 30000,
        search_goto_timeout_ms: int = 25000,
        search_wait_ms: int = 10000,
        chromium_executable: str | Path | None = None,
    ) -> None:
        self.base_dir = Path(base_dir) if base_dir is not None else _default_base_dir()
        self._headless = headless
        self._navigation_timeout_ms = navigation_timeout_ms
        self._search_goto_timeout_ms = search_goto_timeout_ms
        self._search_wait_ms = search_wait_ms
        # Phase 14: share the system Chromium when the owner asks for
        # it (env UNIQUE_AI_CHROMIUM_EXECUTABLE). None = Playwright's
        # bundled Chromium, exactly as before.
        if chromium_executable is not None:
            self._chromium_executable = str(chromium_executable)
        else:
            self._chromium_executable = _default_chromium_executable()

        # Per-agent state (plain data, lock-guarded; see module docstring).
        self._state_lock = threading.Lock()
        self._states: dict[str, dict] = {
            name: self._fresh_state(name) for name in AGENT_NAMES
        }
        # Phase 8 (§14): the USER side-browser workspace has a state row
        # too (same shape) — its own profile, isolated from the agents.
        self._states[USER_WORKSPACE_NAME] = self._fresh_state(USER_WORKSPACE_NAME)
        # Playwright objects — touched ONLY on the browser thread.
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="workspace-browser"
        )
        self._executor_shutdown = False
        self._playwright = None  # sync_playwright instance (browser thread)
        self._contexts: dict[str, object] = {}
        self._pages: dict[str, object] = {}
        self._relay: EgressRelay | None = None
        self._proxy: dict | None = None
        self._ignore_https_errors = False
        self._browser_started = False

    # -- state ---------------------------------------------------------------

    def _fresh_state(self, agent: str) -> dict:
        return {
            "agent": agent,
            "status": "closed",
            "current_url": "",
            "current_title": "",
            "current_task": "",
            "tabs": [],
            "searches": [],
            "results": [],
            "results_engine": "",
            "logs": [],
            "last_error": "",
            "recovery_status": "ok",
            "screenshot_count": 0,
            "profile_dir": str(self.base_dir / agent),
            # Phase 6 (v3 §6): shared results from other agents,
            # downloaded / uploaded file names, last read-page summary.
            "shared_results": [],
            "downloads": [],
            "uploads": [],
            "last_read": {},
        }

    def _downloads_dir(self, agent: str) -> Path:
        path = self.base_dir / agent / "downloads"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _uploads_dir(self, agent: str) -> Path:
        path = self.base_dir / agent / "uploads"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _log(self, agent: str, message: str) -> None:
        with self._state_lock:
            state = self._states[agent]
            state["logs"].append({"at": _iso_now(), "message": message})
            del state["logs"][: -_MAX_LOG_ENTRIES]

    def _set(self, agent: str, **fields) -> None:
        with self._state_lock:
            self._states[agent].update(fields)

    def _state_copy(self, agent: str) -> dict:
        with self._state_lock:
            return copy.deepcopy(self._states[agent])

    # -- public API (each call runs on the browser thread) -------------------

    def list_workspaces(self) -> list[dict]:
        """Status of all seven workspaces. Never launches a browser."""
        return [self.to_dict(self._state_copy(name)) for name in AGENT_NAMES]

    def status(self, agent: str) -> dict:
        """Status of one workspace. Never launches a browser."""
        return self.to_dict(self._state_copy(normalize_workspace_name(agent)))

    def navigate(self, agent: str, url: str, task: str | None = None) -> dict:
        """Load ``url`` in the agent's own workspace (real page load)."""
        agent = normalize_workspace_name(agent)
        url = (url or "").strip()
        if not url:
            raise WorkspaceValidationError("URL must not be empty.")
        if len(url) > _MAX_URL_CHARS:
            raise WorkspaceValidationError("URL is too long.")
        if not _is_http_url(url):
            raise WorkspaceValidationError(
                "URL must start with http:// or https://."
            )
        try:
            outcome = self._submit(
                self._do_navigate, agent, url, task, timeout=120
            )
        except WorkspaceError:
            raise
        except Exception as exc:  # executor / timeout failure
            raise WorkspaceError(f"Navigation failed: {exc}") from exc
        return outcome

    def search(
        self, agent: str, query: str, engine: str | None = None
    ) -> dict:
        """Run a real search in the agent's own workspace.

        ``engine`` selects one engine (``duckduckgo`` / ``bing`` /
        ``wikipedia``); when omitted the chain duckduckgo → bing →
        wikipedia is tried in order. Returns the outcome dict — with
        real results when an engine answered, or
        ``status == "challenge_detected"`` and empty results when every
        engine served a bot-block page. Never fabricates results.
        """
        agent = normalize_workspace_name(agent)
        query = (query or "").strip()
        if not query:
            raise WorkspaceValidationError("Search query must not be empty.")
        if len(query) > _MAX_QUERY_CHARS:
            raise WorkspaceValidationError("Search query is too long.")
        if engine is not None and engine not in _SEARCH_ENGINES:
            raise WorkspaceValidationError(
                "engine must be one of: " + ", ".join(_SEARCH_ENGINES) + "."
            )
        try:
            return self._submit(
                self._do_search, agent, query, engine, timeout=240
            )
        except WorkspaceError:
            raise
        except Exception as exc:
            raise WorkspaceError(f"Search failed: {exc}") from exc

    def screenshot(self, agent: str) -> bytes:
        """A real PNG screenshot of the agent's current page.

        Opens the workspace (on a blank page) when it was never opened.
        """
        agent = normalize_workspace_name(agent)
        try:
            return self._submit(self._do_screenshot, agent, timeout=90)
        except WorkspaceError:
            raise
        except Exception as exc:
            raise WorkspaceError(f"Screenshot failed: {exc}") from exc

    def close(self, agent: str) -> dict:
        """Close the agent's browser context. The profile directory is
        kept on disk, so the next open resumes the same profile."""
        agent = normalize_workspace_name(agent)
        try:
            return self._submit(self._do_close, agent, timeout=60)
        except WorkspaceError:
            raise
        except Exception as exc:
            raise WorkspaceError(f"Close failed: {exc}") from exc

    # -- Phase 6 (Master Plan 2 v3, §6) -----------------------------------
    # Read pages, fill forms (submit only with explicit confirmation),
    # download / upload files, run multi-step workflows, share results
    # between agents. All browser work runs on the browser thread,
    # following the existing patterns above.

    def read_page(self, agent: str) -> dict:
        """Visible text of the agent's current page (capped), + URL and
        title. Opens the workspace (blank page) when never opened."""
        agent = normalize_workspace_name(agent)
        try:
            return self._submit(self._do_read_page, agent, timeout=90)
        except WorkspaceError:
            raise
        except Exception as exc:
            raise WorkspaceError(f"Read page failed: {exc}") from exc

    def fill_form(
        self,
        agent: str,
        fields: list[dict],
        submit_selector: str | None = None,
        confirm: bool = False,
    ) -> dict:
        """Fill form fields in the agent's current page.

        ``fields`` is a list of ``{"selector": css, "value": str}``.
        A submit button is clicked ONLY when ``confirm`` is True — a
        form submit is a sensitive action (v3 §6: owner approval
        before a sensitive action), so ``submit_selector`` without
        ``confirm=True`` is a 400 at the API layer / a validation
        error here, never a silent submit.
        """
        agent = normalize_workspace_name(agent)
        if not isinstance(fields, list) or not fields:
            raise WorkspaceValidationError(
                "fields must be a non-empty list of {selector, value}."
            )
        cleaned: list[tuple[str, str]] = []
        for entry in fields:
            if not isinstance(entry, dict):
                raise WorkspaceValidationError(
                    "Each field must be an object with selector and value."
                )
            selector = (entry.get("selector") or "").strip()
            value = entry.get("value")
            if not selector:
                raise WorkspaceValidationError(
                    "Each field needs a non-empty selector."
                )
            if not isinstance(value, str):
                raise WorkspaceValidationError(
                    "Each field value must be a string."
                )
            cleaned.append((selector, value))
        submit = (submit_selector or "").strip() or None
        if submit is not None and confirm is not True:
            raise WorkspaceValidationError(
                "Submitting a form requires explicit confirmation: "
                "pass confirm=true."
            )
        try:
            return self._submit(
                self._do_fill, agent, cleaned, submit, bool(confirm), timeout=90
            )
        except WorkspaceError:
            raise
        except Exception as exc:
            raise WorkspaceError(f"Fill form failed: {exc}") from exc

    def download_file(
        self, agent: str, url: str, filename: str | None = None
    ) -> dict:
        """Download ``url`` through the agent's browser into
        ``<base_dir>/<agent>/downloads/``. Returns name/size/bytes."""
        agent = normalize_workspace_name(agent)
        url = (url or "").strip()
        if not url:
            raise WorkspaceValidationError("URL must not be empty.")
        if len(url) > _MAX_URL_CHARS:
            raise WorkspaceValidationError("URL is too long.")
        if not _is_http_url(url):
            raise WorkspaceValidationError(
                "URL must start with http:// or https://."
            )
        name = _safe_filename(filename) if filename is not None else None
        try:
            return self._submit(
                self._do_download, agent, url, name, timeout=120
            )
        except WorkspaceError:
            raise
        except Exception as exc:
            raise WorkspaceError(f"Download failed: {exc}") from exc

    def attach_file(self, agent: str, selector: str, filename: str) -> dict:
        """Attach a file the owner already uploaded into the agent's
        ``uploads/`` dir to a ``<input type=file>`` on the current
        page. The file must already exist there; otherwise an error."""
        agent = normalize_workspace_name(agent)
        selector = (selector or "").strip()
        if not selector:
            raise WorkspaceValidationError("selector must not be empty.")
        name = _safe_filename(filename)
        path = self.base_dir / agent / "uploads" / name
        if not path.is_file():
            raise WorkspaceValidationError(
                f"No uploaded file {name!r} in {agent}'s uploads "
                "directory — upload it first."
            )
        try:
            return self._submit(
                self._do_attach, agent, selector, name, timeout=90
            )
        except WorkspaceError:
            raise
        except Exception as exc:
            raise WorkspaceError(f"Attach file failed: {exc}") from exc

    def register_upload(self, agent: str, filename: str) -> dict:
        """Record an already-saved upload in the agent's state (called
        by the API layer after it writes the file). The file must
        exist in the agent's ``uploads/`` dir."""
        agent = normalize_workspace_name(agent)
        name = _safe_filename(filename)
        path = self.base_dir / agent / "uploads" / name
        if not path.is_file():
            raise WorkspaceValidationError(
                f"No uploaded file {name!r} in {agent}'s uploads directory."
            )
        with self._state_lock:
            state = self._states[agent]
            if name not in state["uploads"]:
                state["uploads"].append(name)
            del state["uploads"][: -_MAX_UPLOADS]
        self._log(agent, f"File uploaded: {name} ({path.stat().st_size} bytes).")
        return {
            "agent": agent,
            "filename": name,
            "size_bytes": path.stat().st_size,
        }

    def run_workflow(self, agent: str, steps: list[dict]) -> dict:
        """Run ``steps`` sequentially in the agent's workspace.

        Each step is ``{"action": "navigate"|"search"|"read"|"fill"|
        "screenshot", ...params}``. Stops on the FIRST failure and
        returns the step index + error — later steps are NOT run.
        Returns per-step outcomes.
        """
        agent = normalize_workspace_name(agent)
        if not isinstance(steps, list) or not steps:
            raise WorkspaceValidationError(
                "steps must be a non-empty list."
            )
        for i, step in enumerate(steps):
            if not isinstance(step, dict) or step.get("action") not in (
                "navigate",
                "search",
                "read",
                "fill",
                "screenshot",
            ):
                raise WorkspaceValidationError(
                    f"Step {i}: action must be one of navigate, search, "
                    "read, fill, screenshot."
                )
        outcomes: list[dict] = []
        for i, step in enumerate(steps):
            action = step["action"]
            try:
                if action == "navigate":
                    result = self.navigate(agent, step.get("url") or "")
                    outcome = {
                        **result,
                        "action": action,
                        "status": "ok",
                        "workspace_status": result.get("status"),
                    }
                elif action == "search":
                    result = self.search(
                        agent,
                        step.get("query") or "",
                        engine=step.get("engine"),
                    )
                    outcome = {
                        **result,
                        "action": action,
                        "status": "ok",
                        "workspace_status": result.get("status"),
                    }
                elif action == "read":
                    result = self.read_page(agent)
                    outcome = {
                        **result,
                        "action": action,
                        "status": "ok",
                        "workspace_status": result.get("status"),
                    }
                elif action == "fill":
                    result = self.fill_form(
                        agent,
                        step.get("fields") or [],
                        submit_selector=step.get("submit_selector"),
                        confirm=bool(step.get("confirm", False)),
                    )
                    outcome = {
                        **result,
                        "action": action,
                        "status": "ok",
                        "workspace_status": result.get("status"),
                    }
                else:  # screenshot
                    png = self.screenshot(agent)
                    outcome = {
                        "action": action,
                        "status": "ok",
                        "workspace_status": "ready",
                        "size_bytes": len(png),
                    }
            except WorkspaceError as exc:
                outcome = {
                    "action": action,
                    "status": "failed",
                    "error": str(exc),
                }
                outcomes.append(outcome)
                return {
                    "agent": agent,
                    "status": "failed",
                    "steps": outcomes,
                    "completed": i,
                    "failed_step": i,
                    "error": str(exc),
                }
            # A step that ran but met a gate / no results is also a
            # failure — stop honestly instead of carrying on blind.
            # (The step's own outcome stays "ok"; the WORKSPACE
            # status it ended in is what names the failure.)
            step_status = outcome.get("workspace_status")
            if step_status in ("error", "challenge_detected", "login_required"):
                failed = {
                    "action": action,
                    "status": "failed",
                    "error": (
                        outcome.get("last_error")
                        or f"Step {i} ({action}) ended with status "
                        f"{step_status}."
                    ),
                }
                outcomes.append(failed)
                return {
                    "agent": agent,
                    "status": "failed",
                    "steps": outcomes,
                    "completed": i,
                    "failed_step": i,
                    "error": failed["error"],
                }
            outcomes.append(outcome)
        return {
            "agent": agent,
            "status": "done",
            "steps": outcomes,
            "completed": len(outcomes),
            "failed_step": None,
            "error": None,
        }

    def share_results(
        self, agent: str, to_agent: str, note: str | None = None
    ) -> dict:
        """Copy the agent's latest search results + last read-page
        summary into the target agent's state as ``shared_results``
        (bounded to the last 5, with from_agent + timestamp). The
        source keeps its own results. Unknown target → error."""
        source = normalize_workspace_name(agent)
        target = normalize_agent_name(to_agent)
        if source == target:
            raise WorkspaceValidationError(
                "An agent cannot share results with itself."
            )
        with self._state_lock:
            source_state = copy.deepcopy(self._states[source])
            entry = {
                "from_agent": source,
                "note": (note or "").strip(),
                "at": _iso_now(),
                "results": list(source_state["results"]),
                "results_engine": source_state["results_engine"],
                "last_read": dict(source_state["last_read"]),
            }
            target_state = self._states[target]
            target_state["shared_results"].append(entry)
            del target_state["shared_results"][: -_MAX_SHARED_RESULTS]
            shared_count = len(target_state["shared_results"])
        self._log(
            source,
            f"Shared {len(entry['results'])} result(s) with {target}.",
        )
        self._log(target, f"Received shared results from {source}.")
        return {
            "agent": target,
            "from_agent": source,
            "note": entry["note"],
            "shared_results_count": shared_count,
            "latest": entry,
        }

    def close_all(self) -> None:
        """Close every open context (browser stays available)."""
        if self._executor_shutdown:
            return
        try:
            self._submit(self._do_close_all, timeout=60)
        except Exception:
            pass

    def shutdown(self) -> None:
        """Close everything: contexts, browser, egress relay, thread.
        Idempotent; safe to call when nothing was ever started."""
        if self._executor_shutdown:
            return
        self._executor_shutdown = True
        try:
            self._submit(self._do_shutdown, timeout=60)
        except Exception:
            pass
        self._executor.shutdown(wait=True)

    # -- executor plumbing ---------------------------------------------------

    def _submit(self, fn, *args, timeout: int):
        if self._executor_shutdown:
            raise WorkspaceError("Workspace manager is shut down.")
        future = self._executor.submit(fn, *args)
        return future.result(timeout=timeout)

    # -- browser-thread work -------------------------------------------------

    def _ensure_started(self) -> None:
        """Start Playwright (and the egress relay when needed). Runs on
        the browser thread; called before any workspace is opened."""
        if self._browser_started:
            return
        proxy = resolve_upstream_proxy()
        if upstream_needs_relay(proxy):
            # Chromium cannot authenticate to this proxy itself (it
            # waits for a 407; the proxy answers 403) — relay it. The
            # raw proxy URL (credentials included) goes to the relay
            # only; it is never logged or written anywhere.
            raw_proxy_url = os.environ.get("HTTPS_PROXY") or os.environ.get(
                "HTTP_PROXY"
            )
            relay = EgressRelay(raw_proxy_url or "")
            relay.start()
            self._relay = relay
            self._proxy = {"server": relay.url}
            # The relay's upstream MITM-re-signs TLS with its own CA,
            # which Chromium cannot validate — ignore cert errors ONLY
            # while the relay is in use (see module docstring).
            self._ignore_https_errors = True
        elif proxy is not None:
            self._proxy = {"server": proxy["server"]}
            self._ignore_https_errors = False
        else:
            self._proxy = None
            self._ignore_https_errors = False
        from playwright.sync_api import sync_playwright

        self._playwright = sync_playwright().start()
        self._browser_started = True

    def _ensure_workspace(self, agent: str):
        """Open (or reuse) the agent's persistent context. Browser thread."""
        if agent in self._pages:
            return self._pages[agent]
        self._ensure_started()
        assert self._playwright is not None
        profile_dir = self.base_dir / agent
        profile_dir.mkdir(parents=True, exist_ok=True)
        args = ["--no-sandbox", "--disable-dev-shm-usage"]
        if self._proxy is None:
            # No proxy configured: force direct so Chromium never picks
            # up a stray proxy from the environment.
            args.append("--no-proxy-server")
        try:
            launch_kwargs: dict = dict(
                user_data_dir=str(profile_dir),
                headless=self._headless,
                args=args,
                proxy=self._proxy,
                ignore_https_errors=self._ignore_https_errors,
                viewport={"width": 1280, "height": 720},
            )
            if self._chromium_executable:
                # Phase 14: run workspaces in the owner's own Chromium
                # instead of Playwright's bundled one (saves ~858 MB).
                launch_kwargs["executable_path"] = self._chromium_executable
            context = self._playwright.chromium.launch_persistent_context(**launch_kwargs)
        except Exception as exc:
            raise WorkspaceError(
                f"Could not open {agent}'s browser workspace: {exc}"
            ) from exc
        page = context.pages[0] if context.pages else context.new_page()
        self._contexts[agent] = context
        self._pages[agent] = page
        self._set(agent, status="ready")
        self._log(agent, f"Workspace opened (profile {profile_dir}).")
        return page

    @staticmethod
    def _detect_gate(page) -> str | None:
        """``login_required`` / ``challenge_detected`` / None for the
        page currently loaded. Never bypasses anything — it only
        reports what the page shows."""
        url = (page.url or "").lower()
        try:
            title = (page.title() or "").lower()
        except Exception:
            title = ""
        try:
            text = (
                page.evaluate(
                    "() => document.body ? "
                    "document.body.innerText.slice(0, 5000) : ''"
                )
                or ""
            ).lower()
        except Exception:
            text = ""
        try:
            # Some bot-block pages (DuckDuckGo's "anomaly" page) carry
            # the marker only in the page source, not the visible text.
            source = (page.content() or "")[:20000].lower()
        except Exception:
            source = ""
        haystack = title + "\n" + text + "\n" + source
        if any(marker in haystack for marker in _CHALLENGE_MARKERS):
            return "challenge_detected"
        if "418" in url or "captcha" in url:
            return "challenge_detected"
        if any(marker in url for marker in _LOGIN_URL_MARKERS):
            return "login_required"
        return None

    def _refresh_tabs(self, agent: str, context, page) -> None:
        tabs = []
        for tab in context.pages:
            try:
                tabs.append({"url": tab.url, "title": tab.title() or ""})
            except Exception:
                continue
        with self._state_lock:
            state = self._states[agent]
            state["tabs"] = tabs
            state["current_url"] = page.url or ""
            try:
                state["current_title"] = page.title() or ""
            except Exception:
                state["current_title"] = ""

    def _do_navigate(self, agent: str, url: str, task: str | None) -> dict:
        from playwright.sync_api import Error as PlaywrightError

        self._set(
            agent,
            status="navigating",
            current_task=task or f"Navigate to {url}",
            last_error="",
            recovery_status="ok",
        )
        self._log(agent, f"Navigating to {url}")
        page = self._ensure_workspace(agent)
        try:
            page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=self._navigation_timeout_ms,
            )
        except PlaywrightError as exc:
            message = str(exc).splitlines()[0] if str(exc) else "navigation failed"
            self._set(
                agent,
                status="error",
                last_error=f"Navigation to {url} failed: {message}",
                recovery_status="retry available — call navigate again",
            )
            self._log(agent, f"Navigation failed: {message}")
            raise WorkspaceError(
                f"Navigation to {url} failed: {message}"
            ) from exc
        page.wait_for_timeout(500)
        gate = self._detect_gate(page)
        context = self._contexts[agent]
        self._refresh_tabs(agent, context, page)
        self._set(
            agent,
            status=gate or "ready",
            current_task=task or f"Navigate to {url}",
        )
        state = self._state_copy(agent)
        if gate:
            self._log(
                agent,
                f"Gate detected ({gate}) at {state['current_url']}",
            )
        else:
            self._log(agent, f"Loaded {state['current_title'] or url}")
        return self.to_dict(state)

    def _extract_results(self, page, selector: str) -> list[dict]:
        """Real result titles/URLs from the loaded results page."""
        try:
            raw = page.eval_on_selector_all(
                selector,
                """(els) => els.slice(0, 10).map((e) => ({
                    title: (e.innerText || e.textContent || '').trim(),
                    url: e.href || ''
                }))""",
            )
        except Exception:
            return []
        results = []
        for entry in raw or []:
            title = (entry.get("title") or "").strip()
            url = _decode_duckduckgo_url((entry.get("url") or "").strip())
            if title and _is_http_url(url):
                results.append({"title": title, "url": url})
        return results

    def _do_search(
        self, agent: str, query: str, engine: str | None
    ) -> dict:
        from playwright.sync_api import Error as PlaywrightError

        engines = [engine] if engine else list(_SEARCH_CHAIN)
        self._set(
            agent,
            status="searching",
            current_task=f"Search: {query}",
            last_error="",
            recovery_status="ok",
        )
        self._log(agent, f"Searching for {query!r} (engines: {', '.join(engines)})")
        page = self._ensure_workspace(agent)
        attempts: list[dict] = []
        for name in engines:
            url_template, selector = _SEARCH_ENGINES[name]
            url = url_template.format(query=_quote_query(query))
            try:
                page.goto(
                    url,
                    wait_until="commit",
                    timeout=self._search_goto_timeout_ms,
                )
            except PlaywrightError as exc:
                message = str(exc).splitlines()[0] if str(exc) else "load failed"
                attempts.append(
                    {"engine": name, "status": "error", "detail": message}
                )
                self._log(agent, f"Search engine {name} failed to load: {message}")
                continue
            # The results render after commit; poll briefly for them.
            deadline_ms = self._search_wait_ms
            waited = 0
            results: list[dict] = []
            while waited <= deadline_ms:
                results = self._extract_results(page, selector)
                if results:
                    break
                page.wait_for_timeout(500)
                waited += 500
            gate = self._detect_gate(page)
            if results:
                self._refresh_tabs(agent, self._contexts[agent], page)
                self._record_search(agent, query, name, "done", results)
                self._set(
                    agent,
                    status="ready",
                    results=results,
                    results_engine=name,
                )
                state = self._state_copy(agent)
                self._log(
                    agent,
                    f"Search {query!r}: {len(results)} results via {name}",
                )
                return self._search_outcome(state, query, name, "ready", results)
            attempts.append(
                {
                    "engine": name,
                    "status": gate or "no_results",
                    "url": page.url,
                }
            )
            self._log(
                agent,
                f"Search engine {name}: no results"
                + (f" ({gate})" if gate else ""),
            )
        # No engine produced results — report honestly, never invent any.
        blocked = any(a["status"] == "challenge_detected" for a in attempts)
        status = "challenge_detected" if blocked else "error"
        detail = "; ".join(
            f"{a['engine']}: {a['status']}" for a in attempts
        )
        self._refresh_tabs(agent, self._contexts[agent], page)
        self._record_search(agent, query, engines[0], status, [])
        self._set(
            agent,
            status=status,
            results=[],
            results_engine="",
            last_error=(
                f"Search for {query!r} produced no results ({detail})."
                + (
                    " The search engine showed a bot-check page."
                    if blocked
                    else ""
                )
            ),
            recovery_status=(
                "needs owner: the search engine is blocking automated "
                "requests from this network"
                if blocked
                else "retry available — call search again"
            ),
        )
        state = self._state_copy(agent)
        return self._search_outcome(state, query, engines[0], status, [])

    def _record_search(
        self, agent: str, query: str, engine: str, status: str, results: list[dict]
    ) -> None:
        with self._state_lock:
            state = self._states[agent]
            state["searches"].append(
                {
                    "query": query,
                    "engine": engine,
                    "status": status,
                    "result_count": len(results),
                    "at": _iso_now(),
                }
            )
            del state["searches"][: -_MAX_SEARCH_HISTORY]

    @staticmethod
    def _search_outcome(
        state: dict, query: str, engine: str, status: str, results: list[dict]
    ) -> dict:
        return {
            "agent": state["agent"],
            "query": query,
            "engine": engine,
            "status": status,
            "results": results,
            "result_count": len(results),
            "current_url": state["current_url"],
            "current_title": state["current_title"],
        }

    def _do_screenshot(self, agent: str) -> bytes:
        from playwright.sync_api import Error as PlaywrightError

        page = self._ensure_workspace(agent)
        try:
            png = page.screenshot(type="png")
        except PlaywrightError as exc:
            message = str(exc).splitlines()[0] if str(exc) else "screenshot failed"
            self._set(agent, status="error", last_error=message)
            raise WorkspaceError(f"Screenshot failed: {message}") from exc
        with self._state_lock:
            self._states[agent]["screenshot_count"] += 1
        self._log(agent, f"Screenshot taken ({len(png)} bytes).")
        return png

    # -- Phase 6 browser-thread work ----------------------------------------

    def _do_read_page(self, agent: str) -> dict:
        page = self._ensure_workspace(agent)
        try:
            text = page.evaluate(
                "() => document.body ? "
                "document.body.innerText.slice(0, 8000) : ''"
            ) or ""
        except Exception as exc:
            raise WorkspaceError(f"Could not read the page: {exc}") from exc
        context = self._contexts[agent]
        self._refresh_tabs(agent, context, page)
        gate = self._detect_gate(page)
        summary = {
            "url": page.url or "",
            "title": page.title() or "",
            "text": text,
            "at": _iso_now(),
        }
        self._set(
            agent,
            status=gate or "ready",
            last_read=summary,
        )
        self._log(
            agent,
            f"Read page {summary['title'] or summary['url']} "
            f"({len(text)} chars).",
        )
        return {
            "agent": agent,
            "url": summary["url"],
            "title": summary["title"],
            "text": text,
            "status": gate or "ready",
        }

    def _do_fill(
        self,
        agent: str,
        fields: list[tuple[str, str]],
        submit_selector: str | None,
        confirm: bool,
    ) -> dict:
        from playwright.sync_api import Error as PlaywrightError

        page = self._ensure_workspace(agent)
        filled = 0
        for selector, value in fields:
            try:
                found = page.evaluate(
                    """([sel, val]) => {
                        const el = document.querySelector(sel);
                        if (!el) return false;
                        el.focus();
                        el.value = val;
                        el.dispatchEvent(new Event('input', {bubbles: true}));
                        el.dispatchEvent(new Event('change', {bubbles: true}));
                        return true;
                    }""",
                    [selector, value],
                )
            except PlaywrightError as exc:
                raise WorkspaceError(
                    f"Could not fill {selector!r}: {exc}"
                ) from exc
            if not found:
                raise WorkspaceError(
                    f"Form field {selector!r} not found on the page."
                )
            filled += 1
        submitted = False
        if submit_selector is not None and confirm:
            try:
                page.click(submit_selector, timeout=10000)
            except PlaywrightError as exc:
                raise WorkspaceError(
                    f"Could not click submit {submit_selector!r}: {exc}"
                ) from exc
            submitted = True
            page.wait_for_timeout(500)
        context = self._contexts[agent]
        self._refresh_tabs(agent, context, page)
        gate = self._detect_gate(page)
        self._set(agent, status=gate or "ready")
        self._log(
            agent,
            f"Filled {filled} field(s)"
            + (" and submitted the form." if submitted else "."),
        )
        state = self._state_copy(agent)
        return {
            "agent": agent,
            "url": state["current_url"],
            "title": state["current_title"],
            "filled": filled,
            "submitted": submitted,
            "status": gate or "ready",
        }

    def _do_download(
        self, agent: str, url: str, filename: str | None
    ) -> dict:
        from playwright.sync_api import Error as PlaywrightError

        page = self._ensure_workspace(agent)
        downloads_dir = self._downloads_dir(agent)
        self._log(agent, f"Downloading {url}")
        try:
            with page.expect_download(timeout=30000) as download_info:
                # The anchor click is the browser's own download: a
                # server that answers Content-Disposition: attachment
                # triggers the download event; a plain page navigation
                # does not.
                page.evaluate(
                    """(targetUrl) => {
                        const a = document.createElement('a');
                        a.href = targetUrl;
                        a.setAttribute('download', '');
                        document.body.appendChild(a);
                        a.click();
                        a.remove();
                    }""",
                    url,
                )
            download = download_info.value
        except PlaywrightError as exc:
            message = str(exc).splitlines()[0] if str(exc) else "download failed"
            self._set(
                agent,
                status="error",
                last_error=f"Download from {url} failed: {message}",
            )
            raise WorkspaceError(
                f"Download from {url} did not start: {message}"
            ) from exc
        name = (
            filename
            if filename is not None
            else _download_filename(download.suggested_filename)
        )
        target = downloads_dir / name
        try:
            download.save_as(str(target))
        except PlaywrightError as exc:
            raise WorkspaceError(
                f"Could not save download {name!r}: {exc}"
            ) from exc
        size = target.stat().st_size
        with self._state_lock:
            state = self._states[agent]
            if name not in state["downloads"]:
                state["downloads"].append(name)
            del state["downloads"][: -_MAX_DOWNLOADS]
        self._log(agent, f"Downloaded {name} ({size} bytes).")
        return {
            "agent": agent,
            "url": url,
            "name": name,
            "filename": name,
            "size_bytes": size,
            "path": str(target),
        }

    def _do_attach(
        self, agent: str, selector: str, filename: str
    ) -> dict:
        from playwright.sync_api import Error as PlaywrightError

        page = self._ensure_workspace(agent)
        path = self.base_dir / agent / "uploads" / filename
        if not path.is_file():
            raise WorkspaceValidationError(
                f"No uploaded file {filename!r} in {agent}'s uploads "
                "directory — upload it first."
            )
        try:
            page.set_input_files(selector, str(path))
        except PlaywrightError as exc:
            raise WorkspaceError(
                f"Could not attach {filename!r} to {selector!r}: {exc}"
            ) from exc
        self._log(agent, f"Attached {filename} to {selector}.")
        return {
            "agent": agent,
            "selector": selector,
            "filename": filename,
            "size_bytes": path.stat().st_size,
        }

    def _do_close(self, agent: str) -> dict:
        context = self._contexts.pop(agent, None)
        self._pages.pop(agent, None)
        if context is not None:
            try:
                context.close()
            except Exception:
                pass
        self._set(
            agent,
            status="closed",
            tabs=[],
            current_url="",
            current_title="",
            current_task="",
        )
        self._log(agent, "Workspace closed (profile kept on disk).")
        return self.to_dict(self._state_copy(agent))

    def _do_close_all(self) -> None:
        for agent in list(self._contexts):
            self._do_close(agent)

    def _do_shutdown(self) -> None:
        self._do_close_all()
        if self._playwright is not None:
            try:
                self._playwright.stop()
            except Exception:
                pass
            self._playwright = None
        self._browser_started = False
        if self._relay is not None:
            try:
                self._relay.stop()
            except Exception:
                pass
            self._relay = None

    # -- public shape ----------------------------------------------------------

    @staticmethod
    def to_dict(state: dict) -> dict:
        """The API-facing shape of one workspace's state."""
        return {
            "agent": state["agent"],
            "status": state["status"],
            "current_url": state["current_url"],
            "current_title": state["current_title"],
            "current_task": state["current_task"],
            "tabs": list(state["tabs"]),
            "searches": list(state["searches"])[-5:],
            "results": list(state["results"]),
            "results_engine": state["results_engine"],
            "result_count": len(state["results"]),
            "logs": [
                f"{entry['at']} — {entry['message']}"
                for entry in state["logs"]
            ][-20:],
            "last_error": state["last_error"],
            "recovery_status": state["recovery_status"],
            "screenshot_count": state["screenshot_count"],
            "profile_dir": state["profile_dir"],
            # Phase 6 (v3 §6): shared results, downloads, uploads,
            # last read-page summary — all bounded (see _fresh_state).
            "shared_results": list(state["shared_results"])[-5:],
            "downloads": list(state["downloads"]),
            "uploads": list(state["uploads"]),
            "last_read": dict(state["last_read"]),
        }


def _safe_filename(name: str | None) -> str:
    """A filename safe to use under an agent's downloads/uploads dir.

    Rejects empty names, ``.`` / ``..``, absolute paths and any path
    separator (no traversal out of the agent's own directory).
    Raises :class:`WorkspaceValidationError` on a bad name.
    """
    cleaned = (name or "").strip()
    if not cleaned or cleaned in (".", ".."):
        raise WorkspaceValidationError("Filename must not be empty.")
    if "/" in cleaned or "\\" in cleaned or "\x00" in cleaned:
        raise WorkspaceValidationError(
            f"Filename {cleaned!r} must not contain a path."
        )
    return cleaned


def _download_filename(name: str | None) -> str:
    """Lenient filename for a server-suggested download name: take the
    basename, fall back to ``download`` when nothing usable remains."""
    base = Path(name or "").name.strip()
    if not base or base in (".", ".."):
        return "download"
    return base


def _quote_query(query: str) -> str:
    from urllib.parse import quote_plus

    return quote_plus(query)
