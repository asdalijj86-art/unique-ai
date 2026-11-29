"""Render verification for the Phase 9 dashboard (Master Plan 1).

Starts the real backend on a THROWAWAY database + throwaway workspace
profiles (never the real database), then drives the served dashboard in
headless Chromium (Playwright) through the real flows: login, every
panel renders, chat send gets a real answer, persona switch works, an
agent card opens its live workspace view. Records page errors and failed
local requests; exits non-zero on any failure. The server is killed and
the throwaway files removed afterwards.

Usage:
    .venv/bin/python scripts/verify_dashboard.py [--keep] [--shot DIR]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "http://127.0.0.1:8123"


def wait_for_health(timeout: int = 30) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(BASE + "/health", timeout=2) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.5)
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="keep throwaway files")
    parser.add_argument("--shot", default="/tmp/phase9-verify", help="screenshot dir")
    args = parser.parse_args()

    tmp = tempfile.mkdtemp(prefix="phase9-verify-")
    db_path = os.path.join(tmp, "verify.db")
    ws_dir = os.path.join(tmp, "workspaces")
    env = dict(os.environ)
    env["DATABASE_URL"] = f"sqlite:///{db_path}"
    env["UNIQUE_AI_WORKSPACE_DIR"] = ws_dir
    env["UNIQUE_AI_SECRET_KEY"] = ""
    env.pop("GEMINI_API_KEY", None)
    # Mock provider is the default; make it explicit.
    env["UNIQUE_AI_PROVIDER"] = "mock"

    server = subprocess.Popen(
        [os.path.join(REPO, ".venv", "bin", "python"), "-m", "uvicorn",
         "backend.main:app", "--host", "127.0.0.1", "--port", "8123"],
        cwd=REPO, env=env,
        stdout=open(os.path.join(tmp, "server.log"), "w"),
        stderr=subprocess.STDOUT,
    )
    checks: list[str] = []
    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = ""):
        checks.append(f"{'PASS' if ok else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""))
        if not ok:
            failures.append(name)

    try:
        if not wait_for_health():
            print("FAIL  server did not answer /health")
            return 1
        check("server /health 200", True)

        from playwright.sync_api import sync_playwright

        os.makedirs(args.shot, exist_ok=True)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page_errors: list[str] = []
            failed_requests: list[str] = []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("console", lambda m: page_errors.append("console." + m.type + ": " + m.text) if m.type == "error" else None)
            page.on("requestfailed", lambda r: failed_requests.append(r.url + " :: " + (r.failure or "")))
            page.on("response", lambda r: failed_requests.append(f"{r.url} :: HTTP {r.status}") if r.status >= 400 and "127.0.0.1" in r.url else None)

            page.goto(BASE + "/", wait_until="networkidle")
            check("login view shown when signed out", page.locator("#loginView").is_visible())
            check("login form present", page.locator("#loginForm").is_visible())

            # Register the owner via the UI, then sign in.
            page.click("#showRegisterBtn")
            page.fill("#regUsername", "owner")
            page.fill("#regPassword", "OwnerPass1")
            page.click("#registerForm button[type=submit]")
            page.wait_for_selector("#registerError:not([hidden])", timeout=5000)
            check("owner registration via UI", "created" in page.locator("#registerError").inner_text())
            page.fill("#loginUsername", "owner")
            page.fill("#loginPassword", "OwnerPass1")
            page.click("#loginForm button[type=submit]")
            page.wait_for_selector("#appView:not([hidden])", timeout=8000)
            check("login via UI shows dashboard", page.locator("#appView").is_visible())

            # Every panel renders.
            for name, sel in [
                ("top bar", ".topbar"),
                ("left panel", ".left-panel"),
                ("center map panel", ".center-panel"),
                ("right panel", ".right-panel"),
                ("bottom agent bar", ".agent-bar"),
                ("UNIQUE avatar", "#avatarUnique"),
                ("UNICA avatar", "#avatarUnica"),
                ("chat input", "#chatInput"),
                ("history list", "#historyList"),
            ]:
                check(f"panel renders: {name}", page.locator(sel).is_visible())
            check("map panel is honest (Phase 10)", "Interactive map arrives in Phase 10" in page.locator(".center-panel").inner_text())
            check("voice note is honest (Phase 11)", "Voice conversation arrives in Phase 11" in page.locator(".left-panel").inner_text())
            check("status pill online", page.locator("#statusPill").inner_text() == "Online")
            check("7 agent cards", page.locator(".agent-card").count() == 7)
            check("agent names", page.locator(".agent-card").first.inner_text().startswith("ORION"))

            # Right panel got real data.
            page.wait_for_function(
                "() => document.querySelector('#systemInfo').innerText.includes('Uptime')",
                timeout=8000,
            )
            check("system info loaded", "Database" in page.locator("#systemInfo").inner_text())
            check("resource bars rendered", page.locator(".res-row").count() == 2)
            check("agent activity listed", page.locator("#agentActivity li").count() == 7)
            check("security status loaded", "Active sessions" in page.locator("#securityInfo").inner_text())

            # Top-bar drawers: each opens with real content.
            page.click("#notificationsBtn")
            page.wait_for_selector("#drawer:not([hidden])")
            check("notifications drawer opens", "auth.login_success" in page.locator("#drawerBody").inner_text())
            page.click("#drawerClose")
            page.click("#voiceSettingsBtn")
            page.wait_for_selector("#drawer:not([hidden])")
            check("voice settings show real voices", "Voice" in page.locator("#drawerBody").inner_text())
            page.click("#drawerClose")
            page.click("#settingsBtn")
            page.wait_for_selector("#drawer:not([hidden])")
            check("settings show providers", "mock" in page.locator("#drawerBody").inner_text().lower())
            page.click("#drawerClose")
            page.click("#profileBtn")
            page.wait_for_selector("#drawer:not([hidden])")
            check("profile shows owner", "owner" in page.locator("#drawerBody").inner_text().lower())
            page.click("#drawerClose")

            # Chat: real send + real answer, persona label shown.
            page.fill("#chatInput", "What is the capital of France?")
            page.click("#chatForm button[type=submit]")
            page.wait_for_function(
                "() => document.querySelector('#chatMeta').innerText.includes('Answered by')",
                timeout=15000,
            )
            chat_text = page.locator("#chatMessages").inner_text()
            check("chat answer rendered", "Paris" in chat_text)
            check("chat meta names provider", "mock" in page.locator("#chatMeta").inner_text())
            check("history gained an entry", page.locator("#historyList li").count() >= 1)

            # Persona switch via avatar click.
            page.click("#avatarUnique")
            page.wait_for_function(
                "() => document.querySelector('#activePersonaName').innerText === 'UNIQUE'",
                timeout=8000,
            )
            check("avatar click switches to UNIQUE", True)
            page.click("#avatarUnica")
            page.wait_for_function(
                "() => document.querySelector('#activePersonaName').innerText === 'UNICA'",
                timeout=8000,
            )
            check("avatar click switches back to UNICA", True)

            # Agent card opens its live workspace view.
            page.locator(".agent-card", has_text="NOVA").click()
            page.wait_for_selector("#drawer:not([hidden])")
            page.wait_for_function(
                "() => document.querySelector('#drawerBody').innerText.includes('Status')",
                timeout=8000,
            )
            check("workspace drawer opens for NOVA", "closed" in page.locator("#drawerBody").inner_text())
            check("workspace drawer has real forms", page.locator("#drawerBody input").count() >= 3)
            page.click("#drawerClose")

            page.screenshot(path=os.path.join(args.shot, "dashboard.png"), full_page=True)
            check("screenshot saved", True, os.path.join(args.shot, "dashboard.png"))
            check("zero page errors", not page_errors, "; ".join(page_errors[:3]))
            check("zero failed local requests", not failed_requests, "; ".join(failed_requests[:3]))
            browser.close()
    finally:
        server.send_signal(signal.SIGTERM)
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
        if not args.keep:
            shutil.rmtree(tmp, ignore_errors=True)

    print("\n".join(checks))
    print(f"\n{len(checks) - len(failures)}/{len(checks)} checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
