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
        }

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
        return self.to_dict(self._state_copy(normalize_agent_name(agent)))

    def navigate(self, agent: str, url: str, task: str | None = None) -> dict:
        """Load ``url`` in the agent's own workspace (real page load)."""
        agent = normalize_agent_name(agent)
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
        agent = normalize_agent_name(agent)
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
        agent = normalize_agent_name(agent)
        try:
            return self._submit(self._do_screenshot, agent, timeout=90)
        except WorkspaceError:
            raise
        except Exception as exc:
            raise WorkspaceError(f"Screenshot failed: {exc}") from exc

    def close(self, agent: str) -> dict:
        """Close the agent's browser context. The profile directory is
        kept on disk, so the next open resumes the same profile."""
        agent = normalize_agent_name(agent)
        try:
            return self._submit(self._do_close, agent, timeout=60)
        except WorkspaceError:
            raise
        except Exception as exc:
            raise WorkspaceError(f"Close failed: {exc}") from exc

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
        }


def _quote_query(query: str) -> str:
    from urllib.parse import quote_plus

    return quote_plus(query)
