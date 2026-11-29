"""Behaviour/render verification for Phase 12 integrations
(Master Plan 1, plan §11).

Starts the real backend on a THROWAWAY database (never the real
one), then proves with REAL evidence:

- GET /api/integrations lists all eight with status
  "needs-credentials" (no credentials configured in this VM) and no
  fake "connected" anywhere.
- POST /api/integrations/{name}/test without credentials returns an
  honest 409 needs-credentials error for every integration.
- Draft → confirm without credentials: draft is created (nothing
  sent), confirm returns 409, the draft stays pending.
- A direct send without confirmation has nowhere to go (404).
- Unauthenticated calls return 401.
- Draft → confirm end-to-end against a STUBBED provider (in-process,
  via the app's own IntegrationService): the confirm executes and
  the draft becomes "executed"; a second confirm is refused (409).
- Dashboard in headless Chromium (egress relay pattern from
  scripts/verify_map.py): the Integrations drawer opens, shows all
  eight cards with honest badges, the Test button shows the real
  409 result, zero page errors, zero failed local requests.
  Screenshot to the shot dir.

Live provider calls against real accounts are UNTESTED here — no
credentials exist in this VM and none may be invented. That is
reported honestly and does not fail the run.

Usage:
    .venv/bin/python scripts/verify_integrations.py [--keep] [--shot DIR]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
BASE = "http://127.0.0.1:8126"
NAMES = (
    "whatsapp", "facebook", "instagram", "tiktok",
    "youtube", "gmail", "drive", "calendar",
)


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


def call(method: str, path: str, token: str | None = None, body: dict | None = None):
    req = urllib.request.Request(
        BASE + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **(
            {"Authorization": f"Bearer {token}"} if token else {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw or b"{}")
        except ValueError:
            return exc.code, {"raw": raw.decode(errors="replace")}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--shot", default="/tmp/phase12-verify")
    args = parser.parse_args()

    tmp = tempfile.mkdtemp(prefix="phase12-verify-")
    db_path = os.path.join(tmp, "verify.db")
    ws_dir = os.path.join(tmp, "workspaces")
    env = dict(os.environ)
    env["DATABASE_URL"] = f"sqlite:///{db_path}"
    env["UNIQUE_AI_WORKSPACE_DIR"] = ws_dir
    env["UNIQUE_AI_SECRET_KEY"] = ""
    for var in (
        "WHATSAPP_ACCESS_TOKEN", "WHATSAPP_PHONE_NUMBER_ID",
        "FACEBOOK_ACCESS_TOKEN", "INSTAGRAM_ACCESS_TOKEN",
        "TIKTOK_ACCESS_TOKEN", "YOUTUBE_API_KEY", "YOUTUBE_ACCESS_TOKEN",
        "GMAIL_ACCESS_TOKEN", "GOOGLE_DRIVE_ACCESS_TOKEN",
        "GOOGLE_CALENDAR_ACCESS_TOKEN", "GEMINI_API_KEY",
    ):
        env.pop(var, None)
    env["UNIQUE_AI_PROVIDER"] = "mock"

    server = subprocess.Popen(
        [os.path.join(REPO, ".venv", "bin", "python"), "-m", "uvicorn",
         "backend.main:app", "--host", "127.0.0.1", "--port", "8126"],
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

    relay = None
    pw_proxy = None
    ignore_https_errors = False
    try:
        from browser.egress_relay import (
            EgressRelay, resolve_upstream_proxy, upstream_needs_relay,
        )
        proxy = resolve_upstream_proxy()
        if upstream_needs_relay(proxy):
            raw = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
            relay = EgressRelay(raw)
            relay.start()
            pw_proxy = {"server": relay.url}
            ignore_https_errors = True
        elif proxy is not None:
            pw_proxy = {"server": proxy["server"]}
    except Exception as exc:
        print(f"NOTE  egress relay could not be configured: {exc}")

    try:
        if not wait_for_health():
            print("FAIL  server did not answer /health")
            return 1
        check("server /health 200", True)

        # --- auth ------------------------------------------------------
        status, _ = call("POST", "/api/auth/register", body={
            "username": "owner", "password": "OwnerPass1"})
        check("register owner 201", status == 201, f"got {status}")
        status, login = call("POST", "/api/auth/login", body={
            "username": "owner", "password": "OwnerPass1"})
        check("login 200", status == 200, f"got {status}")
        token = login.get("token", "")
        check("login returned a token", bool(token))

        status, _ = call("GET", "/api/integrations")
        check("unauthenticated list is 401", status == 401, f"got {status}")

        # --- list: all eight, honest needs-credentials -----------------
        status, listed = call("GET", "/api/integrations", token=token)
        check("list integrations 200", status == 200, f"got {status}")
        names = [e["name"] for e in listed] if status == 200 else []
        check("all eight integrations listed, in order", names == list(NAMES), str(names))
        check("every integration needs-credentials (no creds in VM)",
              all(e["status"] == "needs-credentials" for e in listed),
              str([e["status"] for e in listed]))
        check("no integration reports status 'connected'",
              all(e["status"] != "connected" for e in listed),
              str([e["status"] for e in listed]))

        # --- detail + live test without credentials --------------------
        status, detail = call("GET", "/api/integrations/gmail", token=token)
        check("gmail detail 200", status == 200, f"got {status}")
        check("gmail detail names its credential",
              any(c["env_var"] == "GMAIL_ACCESS_TOKEN" for c in detail.get("required_credentials", [])))
        all_409 = True
        for name in NAMES:
            status, body = call("POST", f"/api/integrations/{name}/test", token=token, body={})
            if status != 409 or "needs credentials" not in str(body.get("detail", "")).lower():
                all_409 = False
                checks.append(f"FAIL  test {name} without creds — got {status}: {body}")
                failures.append(f"test {name} without creds")
        check("live test without credentials is honest 409 for all eight", all_409)
        status, listed2 = call("GET", "/api/integrations", token=token)
        check("list still needs-credentials after failed tests",
              all(e["status"] == "needs-credentials" for e in listed2))

        # --- draft → confirm without credentials -----------------------
        status, draft = call("POST", "/api/integrations/whatsapp/draft", token=token, body={
            "action": "send_message",
            "payload": {"to": "+96812345678", "body": "hello from verification"},
        })
        check("draft created 200 (nothing sent)", status == 200, f"got {status}: {draft}")
        draft_id = draft.get("id", "")
        check("draft is pending + requires confirmation",
              draft.get("status") == "pending" and draft.get("requires_confirmation") is True)
        status, body = call("POST", "/api/integrations/whatsapp/confirm", token=token, body={"draft_id": draft_id})
        check("confirm without credentials is 409", status == 409, f"got {status}: {body}")
        status, drafts = call("GET", "/api/integrations/whatsapp/drafts", token=token)
        check("draft stays pending after refused confirm",
              status == 200 and drafts and drafts[0]["status"] == "pending",
              str(drafts)[:200])

        # --- no direct send --------------------------------------------
        status, _ = call("POST", "/api/integrations/whatsapp/send", token=token, body={})
        check("no direct send endpoint (404)", status == 404, f"got {status}")
        status, _ = call("POST", "/api/integrations/gmail/send", token=token, body={})
        check("no direct gmail send endpoint (404)", status == 404, f"got {status}")

        # --- read without credentials ------------------------------------
        status, _ = call("POST", "/api/integrations/drive/read", token=token,
                         body={"action": "list_files", "params": {}})
        check("read without credentials is 409", status == 409, f"got {status}")

        # --- draft → confirm end-to-end, stubbed provider (in-process) --
        try:
            from fastapi.testclient import TestClient
            from backend.main import create_app
            from config.settings import Settings
            from database.models import Base
            from database.session import reset_engine
            from sqlalchemy import create_engine
            from sqlalchemy.orm import sessionmaker

            stub_db = os.path.join(tmp, "stub.db")
            stub_settings = Settings(database_url=f"sqlite:///{stub_db}")
            engine = create_engine(stub_settings.database_url, connect_args={"check_same_thread": False})
            Base.metadata.create_all(bind=engine)
            reset_engine()
            factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

            def override_get_db():
                db = factory()
                try:
                    yield db
                finally:
                    db.close()

            from backend.main import get_db
            app = create_app(stub_settings)
            app.dependency_overrides[get_db] = override_get_db
            with TestClient(app) as stub_client:
                stub_client.post("/api/auth/register", json={"username": "owner", "password": "OwnerPass1"})
                stub_login = stub_client.post("/api/auth/login", json={"username": "owner", "password": "OwnerPass1"})
                stub_token = stub_login.json()["token"]
                stub_headers = {"Authorization": f"Bearer {stub_token}"}
                service = app.state.integration_service
                integration = service.get("calendar")
                os.environ["GOOGLE_CALENDAR_ACCESS_TOKEN"] = "fake-token-for-verification-only"
                integration._mutate = lambda action, payload: {"id": "evt-verify", "summary": payload["summary"]}
                resp = stub_client.post(
                    "/api/integrations/calendar/draft", headers=stub_headers,
                    json={"action": "create_event", "payload": {
                        "summary": "Verify event",
                        "start": "2026-12-01T09:00:00+04:00",
                        "end": "2026-12-01T10:00:00+04:00",
                    }},
                )
                stub_draft_id = resp.json().get("id", "")
                check("stubbed draft created", resp.status_code == 200, f"got {resp.status_code}")
                resp = stub_client.post(
                    "/api/integrations/calendar/confirm", headers=stub_headers,
                    json={"draft_id": stub_draft_id},
                )
                check("stubbed confirm executes the draft",
                      resp.status_code == 200 and resp.json().get("status") == "executed",
                      f"got {resp.status_code}: {resp.text[:200]}")
                check("stubbed confirm returns the provider result",
                      resp.json().get("result") == {"id": "evt-verify", "summary": "Verify event"})
                resp = stub_client.post(
                    "/api/integrations/calendar/confirm", headers=stub_headers,
                    json={"draft_id": stub_draft_id},
                )
                check("second confirm of the same draft is refused (409)", resp.status_code == 409)
            app.dependency_overrides.clear()
            reset_engine()
            engine.dispose()
            os.environ.pop("GOOGLE_CALENDAR_ACCESS_TOKEN", None)
        except Exception as exc:
            check("stubbed draft → confirm end-to-end", False, repr(exc))

        # --- dashboard render -------------------------------------------
        try:
            from playwright.sync_api import sync_playwright

            os.makedirs(args.shot, exist_ok=True)
            with sync_playwright() as pw:
                browser = pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
                context = browser.new_context(
                    viewport={"width": 1440, "height": 900},
                    proxy=pw_proxy, ignore_https_errors=ignore_https_errors,
                )
                page = context.new_page()
                page_errors: list[str] = []
                failed_local: list[str] = []
                page.on("pageerror", lambda e: page_errors.append(str(e)))
                # Console "Failed to load resource" lines are Chromium
                # reporting an HTTP error status for a fetch — the
                # intentional 409 from the Test button below is exactly
                # such a line, not an app error. Only real JS exceptions
                # (pageerror) and other console errors count here.
                page.on("console", lambda m: page_errors.append("console." + m.type + ": " + m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)

                def _on_request_failed(r):
                    if "ERR_ABORTED" in (r.failure or ""):
                        return
                    if "127.0.0.1" in r.url:
                        failed_local.append(r.url + " " + (r.failure or ""))

                page.on("requestfailed", _on_request_failed)
                page.goto(BASE + "/", wait_until="networkidle")
                check("login view shown when signed out", page.locator("#loginView").is_visible())
                # Sign in as the owner created via the API above (the
                # throwaway DB's first account — a second registration
                # here would be a non-owner and the drawer is owner-only).
                page.fill("#loginUsername", "owner")
                page.fill("#loginPassword", "OwnerPass1")
                page.click("#loginForm button[type=submit]")
                page.wait_for_selector("#appView", state="visible", timeout=10000)
                check("login via UI shows dashboard", page.locator("#appView").is_visible())
                check("Integrations button present in top bar",
                      page.locator("#integrationsBtn").is_visible())
                page.click("#integrationsBtn")
                page.wait_for_selector(".int-card", timeout=10000)
                cards = page.locator(".int-card")
                check("drawer shows all eight integration cards", cards.count() == 8, f"got {cards.count()}")
                drawer_text = page.locator("#drawerBody").inner_text()
                missing = [n for n in ("WhatsApp", "Facebook", "Instagram", "TikTok", "YouTube", "Gmail", "Google Drive", "Calendar") if n not in drawer_text]
                check("drawer names all eight services", not missing, str(missing))
                check("drawer shows eight needs-credentials badges",
                      page.locator(".int-needs-credentials").count() == 8,
                      f"count={page.locator('.int-needs-credentials').count()}")
                check("drawer shows no fake Connected badge", "Connected" not in drawer_text)
                page.locator(".int-card", has_text="Gmail").locator("text=Test connection").click()
                page.wait_for_timeout(1500)
                gmail_text = page.locator(".int-card", has_text="Gmail").inner_text()
                check("Test connection shows the real needs-credentials result",
                      "needs-credentials" in gmail_text and "GMAIL_ACCESS_TOKEN" in gmail_text,
                      gmail_text[:300])
                page.screenshot(path=os.path.join(args.shot, "integrations.png"))
                check("screenshot saved", os.path.exists(os.path.join(args.shot, "integrations.png")))
                check("zero page/console errors", not page_errors, str(page_errors[:3]))
                check("zero failed local requests", not failed_local, str(failed_local[:3]))
                browser.close()
        except Exception as exc:
            check("dashboard render", False, repr(exc))

        print("UNTESTED  live provider calls against real accounts — no credentials for any of the eight services exist in this VM and none may be invented; all eight ship as needs-credentials.")
        print("UNTESTED  TikTok / YouTube video publishing — the upload flows are not built in this phase; drafts for them are refused honestly.")
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except Exception:
            server.kill()
        if relay is not None:
            relay.stop()
        if not args.keep:
            shutil.rmtree(tmp, ignore_errors=True)

    for line in checks:
        print(line)
    print(f"\n{len(checks) - len(failures)}/{len(checks)} checks passed, {len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
