"""Behaviour/render verification for Phase 13 security + Master Lock
(Master Plan 1, plan §12).

Starts the real backend on a THROWAWAY database (never the real
one), then proves with REAL evidence:

- Permission refusal: NOVA's browse revoked → agent-context navigate
  is 403 and a ``security.permission_denied`` audit row appears.
- The audit API lists the events the test actions created.
- Full backup round-trip: backup → wipe a test memory → restore →
  the memory is back; restore without confirmation / wrong id is
  refused.
- Emergency stop → mutating APIs refuse 423 → unlock restores them.
- Destructive calls without confirmation are refused (memory delete,
  close-all, restore, permission change).
- An agent-context permission-change attempt is refused (403).
- The biometrics endpoint reports honest capability (enrolled 0,
  platform authenticator "not-checked" server-side).
- Dashboard in headless Chromium (egress relay pattern from
  scripts/verify_integrations.py): the Security drawer opens with a
  Master Lock button, audit trail, backup controls, the 7-agent
  permissions matrix and the biometric line honestly reporting "NO
  platform authenticator" on this device; the lock banner appears
  while locked. Zero page errors, zero failed local requests.
  Screenshot to the shot dir.

Live biometric verification on a real device is UNTESTED here — this
VM's headless Chromium has no platform authenticator. That is
reported honestly and does not fail the run.

Usage:
    .venv/bin/python scripts/verify_security.py [--keep] [--shot DIR]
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
BASE = "http://127.0.0.1:8127"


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


def call(method: str, path: str, token: str | None = None, body: dict | None = None,
         headers: dict | None = None):
    hdrs = {"Content-Type": "application/json"}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(
        BASE + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers=hdrs,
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
    parser.add_argument("--shot", default="/tmp/phase13-verify")
    args = parser.parse_args()

    tmp = tempfile.mkdtemp(prefix="phase13-verify-")
    db_path = os.path.join(tmp, "verify.db")
    ws_dir = os.path.join(tmp, "workspaces")
    env = dict(os.environ)
    env["DATABASE_URL"] = f"sqlite:///{db_path}"
    env["UNIQUE_AI_WORKSPACE_DIR"] = ws_dir
    # A real Fernet key (throwaway, generated here) so the backup is
    # proven encrypted — with an empty key the envelope is honestly
    # plaintext instead (see documentation/security.md).
    from cryptography.fernet import Fernet

    env["UNIQUE_AI_SECRET_KEY"] = Fernet.generate_key().decode()
    # Phase 11 fix: a throwaway AES-256 memory key too. Without it
    # POST /api/memory fails closed with 503 ("UNIQUE_AI_MEMORY_KEY
    # is not set") and the backup round-trip below could never run —
    # the script reported 46/51 with the memory create/delete/restore
    # checks failing on a missing key, not on a product defect.
    from security.memory_encryption import generate_memory_key

    env["UNIQUE_AI_MEMORY_KEY"] = generate_memory_key()
    env.pop("GEMINI_API_KEY", None)
    env["UNIQUE_AI_PROVIDER"] = "mock"

    server = subprocess.Popen(
        [os.path.join(REPO, ".venv", "bin", "python"), "-m", "uvicorn",
         "backend.main:app", "--host", "127.0.0.1", "--port", "8127"],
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

        status, _ = call("POST", "/api/auth/register", body={
            "username": "owner", "password": "OwnerPass1"})
        check("register owner 201", status == 201, f"got {status}")
        status, login = call("POST", "/api/auth/login", body={
            "username": "owner", "password": "OwnerPass1"})
        check("login 200", status == 200, f"got {status}")
        token = login.get("token", "")
        check("login returned a token", bool(token))

        # --- permissions: defaults, then revoke NOVA browse -----------
        status, agents = call("GET", "/api/security/agents", token=token)
        check("permissions matrix lists all seven agents",
              status == 200 and [a["name"] for a in agents["agents"]] ==
              ["ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS"],
              f"got {status}")
        check("all permissions granted by default",
              all(all(p for p in a["permissions"].values()) for a in agents["agents"]))
        status, body = call("POST", "/api/security/agents/NOVA/permissions",
                            token=token, body={"permissions": {"browse": False}})
        check("permission change without confirmation is refused (400)",
              status == 400, f"got {status}: {body}")
        status, body = call("POST", "/api/security/agents/NOVA/permissions",
                            token=token, body={"permissions": {"browse": False}, "confirm": True})
        check("permission change with confirmation 200",
              status == 200 and body["permissions"]["browse"] is False, f"got {status}: {body}")

        # --- permission refusal at the point of action -----------------
        status, body = call("POST", "/api/workspaces/NOVA/navigate",
                            token=token, body={"url": "https://example.com"},
                            headers={"X-Agent-Name": "NOVA"})
        check("agent without browse gets 403 on workspace navigate",
              status == 403 and "browse" in str(body.get("detail", "")), f"got {status}: {body}")
        status, audit = call("GET", "/api/security/audit?event=security.permission_denied",
                             token=token)
        check("audit row appears for the refused navigate",
              status == 200 and audit["total"] >= 1 and "NOVA" in audit["events"][0]["detail"],
              str(audit)[:200])

        # --- agent context can never change permissions ----------------
        status, body = call("POST", "/api/security/agents/NOVA/permissions",
                            token=token, body={"permissions": {"browse": True}, "confirm": True},
                            headers={"X-Agent-Name": "NOVA"})
        check("agent-context permission change is refused (403)",
              status == 403 and "Agents may never" in str(body.get("detail", "")), f"got {status}: {body}")
        status, audit = call("GET", "/api/security/audit?event=security.agent_refused",
                             token=token)
        check("audit row appears for the refused agent attempt",
              status == 200 and audit["total"] >= 1, str(audit)[:200])

        # --- audit API lists events from the actions above -------------
        status, audit = call("GET", "/api/security/audit?limit=50", token=token)
        events = [e["event"] for e in audit.get("events", [])]
        check("audit API lists login + permission change + denials",
              status == 200 and "auth.login_success" in events
              and "security.permissions_changed" in events
              and "security.permission_denied" in events, str(events))

        # --- full backup round-trip ------------------------------------
        status, created = call("POST", "/api/memory", token=token, body={
            "content": "Verify backup round-trip.", "kind": "note",
            "persona": "shared", "title": "Verify note"})
        check("test memory created 201", status == 201, f"got {status}")
        memory_id = created.get("id")
        status, envelope = call("GET", "/api/security/backup", token=token)
        check("full backup 200, encrypted, has an id",
              status == 200 and envelope.get("format") == "unique-ai-full-backup"
              and envelope.get("encrypted") is True and bool(envelope.get("id")),
              f"got {status}: {str(envelope)[:200]}")
        status, _ = call("DELETE", f"/api/memory/{memory_id}", token=token)
        check("memory delete without confirmation is refused (400)", status == 400, f"got {status}")
        status, _ = call("DELETE", f"/api/memory/{memory_id}?confirm=true", token=token)
        check("memory delete with confirmation 200", status == 200, f"got {status}")
        status, found = call("GET", "/api/memory/search?q=Verify", token=token)
        check("memory is gone after delete", status == 200 and found["memories"] == [])
        status, body = call("POST", "/api/security/restore", token=token, body={
            "backup": envelope, "mode": "merge", "backup_id": envelope["id"]})
        check("restore without confirmation is refused (400)", status == 400, f"got {status}")
        status, restored = call("POST", "/api/security/restore", token=token, body={
            "backup": envelope, "mode": "merge", "confirm": True, "backup_id": envelope["id"]})
        check("restore with confirmation + id 200, memory imported",
              status == 200 and restored.get("memory", {}).get("counts", {}).get("memories", {}).get("imported") == 1,
              f"got {status}: {str(restored)[:300]}")
        status, found = call("GET", "/api/memory/search?q=Verify", token=token)
        check("memory is back after restore",
              status == 200 and len(found["memories"]) == 1
              and found["memories"][0]["content"] == "Verify backup round-trip.",
              str(found)[:200])

        # --- close-all needs confirmation -------------------------------
        status, _ = call("POST", "/api/workspaces/close-all", token=token, body={})
        check("close-all without confirmation is refused (400)", status == 400, f"got {status}")
        status, body = call("POST", "/api/workspaces/close-all", token=token, body={"confirm": True})
        check("close-all with confirmation 200", status == 200 and body.get("count") == 0, f"got {status}: {body}")

        # --- biometrics: honest capability ------------------------------
        status, bio = call("GET", "/api/security/biometrics", token=token)
        check("biometrics endpoint reports rp_id + enrolled 0 + not-checked",
              status == 200 and bio.get("rp_id") == "localhost"
              and bio.get("enrolled_count") == 0
              and bio.get("platform_authenticator") == "not-checked",
              f"got {status}: {str(bio)[:200]}")

        # --- emergency stop → locked → unlock ---------------------------
        status, body = call("POST", "/api/security/emergency-stop", token=token, body={})
        check("emergency stop without confirmation is refused (400)", status == 400, f"got {status}")
        status, stopped = call("POST", "/api/security/emergency-stop", token=token, body={"confirm": True})
        check("emergency stop 200, locked",
              status == 200 and stopped.get("locked") is True, f"got {status}: {stopped}")
        status, state = call("GET", "/api/security/status", token=token)
        check("lock status reports locked", status == 200 and state.get("locked") is True)
        status, workspaces = call("GET", "/api/workspaces", token=token)
        check("all workspaces closed after emergency stop",
              status == 200 and all(w["status"] == "closed" for w in workspaces),
              str([(w["agent"], w["status"]) for w in workspaces]))
        locked_refusals = True
        for method, path, payload in [
            ("POST", "/api/brain/chat", {"message": "hello"}),
            ("POST", "/api/agents/NOVA/task", {"title": "x"}),
            ("POST", "/api/tasks/distribute", {"request": "hello"}),
            ("POST", "/api/memory", {"content": "x", "kind": "note"}),
        ]:
            status, body = call(method, path, token=token, body=payload)
            if status != 423:
                locked_refusals = False
                checks.append(f"FAIL  locked {path} — got {status}: {body}")
                failures.append(f"locked {path}")
        check("mutating APIs refuse with 423 while locked", locked_refusals)
        status, _ = call("GET", "/api/agents", token=token)
        check("reads still work while locked", status == 200, f"got {status}")
        status, body = call("POST", "/api/security/unlock", token=token, body={})
        check("unlock without confirmation is refused (400)", status == 400, f"got {status}")
        status, unlocked = call("POST", "/api/security/unlock", token=token, body={"confirm": True})
        check("unlock 200, unlocked", status == 200 and unlocked.get("locked") is False, f"got {status}")
        status, chat = call("POST", "/api/brain/chat", token=token, body={"message": "What is the capital of France?"})
        check("chat works again after unlock", status == 200 and "Paris" in chat.get("answer", ""), f"got {status}: {str(chat)[:200]}")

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
                page.on("console", lambda m: page_errors.append("console." + m.type + ": " + m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)

                def _on_request_failed(r):
                    if "ERR_ABORTED" in (r.failure or ""):
                        return
                    if "127.0.0.1" in r.url:
                        failed_local.append(r.url + " " + (r.failure or ""))

                page.on("requestfailed", _on_request_failed)
                page.goto(BASE + "/", wait_until="networkidle")
                check("login view shown when signed out", page.locator("#loginView").is_visible())
                page.fill("#loginUsername", "owner")
                page.fill("#loginPassword", "OwnerPass1")
                page.click("#loginForm button[type=submit]")
                page.wait_for_selector("#appView", state="visible", timeout=10000)
                check("login via UI shows dashboard", page.locator("#appView").is_visible())
                check("Security button present in top bar", page.locator("#securityBtn").is_visible())
                check("lock banner hidden while unlocked", page.locator("#lockBanner").is_hidden())
                page.click("#securityBtn")
                page.wait_for_selector("#securityLockBtn", timeout=10000)
                drawer_text = page.locator("#drawerBody").inner_text()
                check("drawer has Master Lock button",
                      "Master Lock" in drawer_text, drawer_text[:300])
                check("drawer shows audit trail section", "Audit trail" in drawer_text)
                check("drawer shows backup & restore section", "Backup & restore" in drawer_text)
                check("drawer shows agent permissions section", "Agent permissions" in drawer_text)
                check("drawer shows biometrics section", "Biometrics" in drawer_text)
                check("permissions matrix has 7 agent rows",
                      page.locator(".perm-table tbody tr").count() == 7,
                      f"count={page.locator('.perm-table tbody tr').count()}")
                check("permissions matrix has 42 checkboxes (7 agents x 6 permissions)",
                      page.locator(".perm-table input[type=checkbox]").count() == 42,
                      f"count={page.locator('.perm-table input[type=checkbox]').count()}")
                check("biometric line honestly reports no authenticator on this device",
                      "NO platform authenticator" in drawer_text, drawer_text[-600:])
                check("audit trail lists the permission change",
                      "security.permissions_changed" in drawer_text)
                page.screenshot(path=os.path.join(args.shot, "security.png"))
                check("screenshot saved", os.path.exists(os.path.join(args.shot, "security.png")))

                # Lock via the API, reload, and the banner must show.
                call("POST", "/api/security/emergency-stop", token=token, body={"confirm": True})
                page.reload(wait_until="networkidle")
                page.wait_for_selector("#lockBanner", state="visible", timeout=10000)
                check("lock banner visible while locked", page.locator("#lockBanner").is_visible())
                check("banner text names the Master Lock",
                      "Master Lock is ON" in page.locator("#lockBanner").inner_text())
                page.screenshot(path=os.path.join(args.shot, "security-locked.png"))
                call("POST", "/api/security/unlock", token=token, body={"confirm": True})
                check("zero page/console errors", not page_errors, str(page_errors[:3]))
                check("zero failed local requests", not failed_local, str(failed_local[:3]))
                browser.close()
        except Exception as exc:
            check("dashboard render", False, repr(exc))

        print("UNTESTED  live biometric verification on a real device — this VM's headless Chromium has no platform authenticator; the dashboard honestly reports 'not supported on this device' and the ceremony code is unit-tested with real P-256 keys.")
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
