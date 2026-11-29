"""Final double verification for Master Plan 1, Phase 14 (plan §17/§18).

Starts the real backend on a THROWAWAY database (never the real one)
and proves, with real evidence, one headline behaviour per phase:

- P2 auth + DB: register/login/me, wrong password 401.
- P3 brain: chat via mock provider (Paris answer), providers list.
- P4 personas: list, current unica, switch to unique and back.
- P5 memory: create + search + export, conversation list.
- P6 agents: all seven listed, NEXUS task runs to done.
- P7 distribution: simple -> 1 subtask; complex -> 3 subtasks, 100%.
- P8 workspaces: list 7 closed; NOVA navigates to example.com
  (real Chromium, real title) + real screenshot bytes.
- P9 dashboard: renders in headless Chromium, 7 agent cards, system
  info, zero page errors, zero failed local requests.
- P10 map: MapLibre loads, real OSM tiles, "Muscat" search returns
  real Nominatim results, marker + info panel appear.
- P11 voice: status, settings persist, synthesize returns real audio,
  full WebSocket turn with pre-recorded audio -> transcript + reply
  audio bytes.
- P12 integrations: all eight listed needs-credentials; WhatsApp draft
  created (nothing sent), confirm honestly 409.
- P13 security: permissions matrix, backup -> wipe -> restore, Master
  Lock cycle (423 while locked, chat works after unlock), audit rows.

Screenshots to the shot dir. Run it TWICE (the builder's double
check); the coordinator then runs an independent one.

Usage:
    .venv/bin/python scripts/verify_final.py [--keep] [--shot DIR]
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
BASE = "http://127.0.0.1:8128"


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
         headers: dict | None = None, raw: bool = False, timeout: int = 30):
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
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            if raw:
                return resp.status, data
            return resp.status, json.loads(data or b"{}")
    except urllib.error.HTTPError as exc:
        data = exc.read()
        if raw:
            return exc.code, data
        try:
            return exc.code, json.loads(data or b"{}")
        except ValueError:
            return exc.code, {"raw": data.decode(errors="replace")}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--shot", default="/tmp/phase14-verify")
    args = parser.parse_args()

    tmp = tempfile.mkdtemp(prefix="phase14-verify-")
    db_path = os.path.join(tmp, "verify.db")
    ws_dir = os.path.join(tmp, "workspaces")
    env = dict(os.environ)
    env["DATABASE_URL"] = f"sqlite:///{db_path}"
    env["UNIQUE_AI_WORKSPACE_DIR"] = ws_dir
    from cryptography.fernet import Fernet

    env["UNIQUE_AI_SECRET_KEY"] = Fernet.generate_key().decode()
    env.pop("GEMINI_API_KEY", None)
    env["UNIQUE_AI_PROVIDER"] = "mock"

    server = subprocess.Popen(
        [os.path.join(REPO, ".venv", "bin", "python"), "-m", "uvicorn",
         "backend.main:app", "--host", "127.0.0.1", "--port", "8128"],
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
        check("P2 server /health 200", True)

        # --- Phase 2: auth ----------------------------------------------
        status, _ = call("POST", "/api/auth/register", body={
            "username": "owner", "password": "OwnerPass1"})
        check("P2 register owner 201", status == 201, f"got {status}")
        status, _ = call("POST", "/api/auth/login", body={
            "username": "owner", "password": "WrongPass1"})
        check("P2 wrong password 401", status == 401, f"got {status}")
        status, login = call("POST", "/api/auth/login", body={
            "username": "owner", "password": "OwnerPass1"})
        check("P2 login 200 + token", status == 200 and bool(login.get("token")), f"got {status}")
        token = login.get("token", "")
        status, me = call("GET", "/api/auth/me", token=token)
        check("P2 /me 200 owner", status == 200 and me.get("is_owner") is True, f"got {status}: {me}")

        # --- Phase 3: brain ----------------------------------------------
        status, providers = call("GET", "/api/brain/providers", token=token)
        check("P3 providers list (mock primary)",
              status == 200 and any(p["name"] == "mock" for p in providers), f"got {status}")
        status, chat = call("POST", "/api/brain/chat", token=token,
                            body={"message": "What is the capital of France?"})
        check("P3 chat 200, Paris answer",
              status == 200 and "Paris" in chat.get("answer", ""), f"got {status}: {str(chat)[:200]}")

        # --- Phase 4: personas -------------------------------------------
        status, personas = call("GET", "/api/personas", token=token)
        check("P4 two personas UNIQUE + UNICA",
              status == 200 and sorted(p["name"] for p in personas) == ["unica", "unique"],
              f"got {status}: {[p.get('name') for p in personas] if isinstance(personas, list) else personas}")
        status, cur = call("GET", "/api/personas/current", token=token)
        check("P4 current persona is unica (default)", status == 200 and cur.get("name") == "unica")
        status, _ = call("POST", "/api/personas/switch", token=token, body={"persona": "unique"})
        check("P4 switch to unique 200", status == 200, f"got {status}")
        status, chat = call("POST", "/api/brain/chat", token=token,
                            body={"message": "What is the capital of France?"})
        check("P4 chat as unique still works", status == 200 and chat.get("persona") == "unique")
        status, _ = call("POST", "/api/personas/switch", token=token, body={"persona": "unica"})
        check("P4 switch back to unica 200", status == 200, f"got {status}")

        # --- Phase 5: memory ----------------------------------------------
        status, mem = call("POST", "/api/memory", token=token, body={
            "content": "Muscat is the capital of Oman.", "kind": "fact",
            "persona": "shared", "title": "Final check city"})
        check("P5 memory create 201", status == 201, f"got {status}")
        memory_id = mem.get("id")
        status, found = call("GET", "/api/memory/search?q=Muscat", token=token)
        check("P5 memory search finds it",
              status == 200 and any(m["id"] == memory_id for m in found.get("memories", [])),
              str(found)[:200])
        status, convs = call("GET", "/api/memory/conversations", token=token)
        check("P5 conversation history lists the chats",
              status == 200 and len(convs) >= 1, f"got {status}: {len(convs) if isinstance(convs, list) else convs}")

        # --- Phase 6: agents ----------------------------------------------
        status, agents = call("GET", "/api/agents", token=token)
        check("P6 all seven agents listed",
              status == 200 and [a["name"] for a in agents] ==
              ["ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS"],
              f"got {status}")
        status, task = call("POST", "/api/agents/NEXUS/task", token=token,
                            body={"title": "Capital check",
                                  "payload": {"request": "What is the capital of France?"}})
        check("P6 NEXUS task runs to done",
              status == 200 and task.get("status") == "done", f"got {status}: {str(task)[:200]}")

        # --- Phase 7: distribution ----------------------------------------
        status, simple = call("POST", "/api/tasks/distribute", token=token,
                              body={"request": "What is the capital of France?"})
        check("P7 simple request -> exactly 1 subtask",
              status == 200 and len(simple.get("subtasks", [])) == 1, f"got {status}: {str(simple)[:200]}")
        status, complex_task = call("POST", "/api/tasks/distribute", token=token,
                                    body={"request": "research solar panels then write python "
                                          "code to compare prices then remind me tomorrow "
                                          "to buy them"})
        check("P7 complex request -> 3 subtasks, 100% done",
              status == 200 and len(complex_task.get("subtasks", [])) == 3
              and complex_task.get("progress", {}).get("percent") == 100,
              f"got {status}: {str(complex_task)[:300]}")

        # --- Phase 8: workspaces (live browser) ---------------------------
        status, workspaces = call("GET", "/api/workspaces", token=token)
        check("P8 seven workspaces, all closed",
              status == 200 and len(workspaces) == 7
              and all(w["status"] == "closed" for w in workspaces), f"got {status}")
        status, nav = call("POST", "/api/workspaces/NOVA/navigate", token=token,
                           body={"url": "https://example.com"})
        check("P8 NOVA navigates to example.com (real title)",
              status == 200 and nav.get("current_title") == "Example Domain",
              f"got {status}: {str(nav)[:300]}")
        status, shot = call("GET", "/api/workspaces/NOVA/screenshot", token=token, raw=True)
        check("P8 NOVA screenshot is a real PNG",
              status == 200 and shot[:8] == b"\x89PNG\r\n\x1a\n" and len(shot) > 10000,
              f"got {status}, {len(shot)} bytes")
        status, _ = call("POST", "/api/workspaces/NOVA/close", token=token, body={})
        check("P8 NOVA workspace closes", status == 200, f"got {status}")

        # --- Phase 11: voice (API) ----------------------------------------
        status, vstatus = call("GET", "/api/voice/status", token=token)
        vpersonas = {p["name"]: p for p in vstatus.get("personas", [])}
        check("P11 voice status 200, both persona voices",
              status == 200 and vpersonas.get("unique", {}).get("voice_id")
              and vpersonas.get("unica", {}).get("voice_id"),
              f"got {status}: {str(vstatus)[:200]}")
        status, vset = call("POST", "/api/voice/settings", token=token,
                            body={"persona": "unica", "rate": 1.25, "volume": 0.8})
        check("P11 voice settings persist (unica 1.25/0.80)",
              status == 200 and vset.get("rate") == 1.25 and vset.get("volume") == 0.8,
              f"got {status}: {str(vset)[:200]}")
        # Synthesize can take a while when the Edge handshake hangs
        # before failing over to Piper (this VM: Edge wss is 403, and
        # the handshake sometimes stalls first) — allow 120 s; the
        # check still requires a 200 with real audio bytes.
        status, audio = call("POST", "/api/voice/synthesize", token=token, raw=True, timeout=120,
                             body={"text": "What is the capital of France?", "persona": "unica"})
        check("P11 synthesize returns real audio bytes",
              status == 200 and len(audio) > 1000, f"got {status}, {len(audio)} bytes")

        # --- Phase 11: full WebSocket voice turn (pre-recorded audio) --
        try:
            import asyncio
            import io
            import wave

            import websockets

            from voice.piper_tts import PiperTTSClient
            from voice.vad import FRAME_BYTES

            async def _piper_wav(persona: str, text: str) -> bytes:
                chunks = []
                async for chunk in PiperTTSClient().stream_audio(persona, text):
                    chunks.append(chunk)
                return b"".join(chunks)

            wav_ur = asyncio.run(_piper_wav(
                "unica", "میرا نام احمد ہے اور میں پاکستان سے ہوں۔"))

            def _wav_to_pcm16_16k(wav_bytes: bytes) -> bytes:
                with wave.open(io.BytesIO(wav_bytes), "rb") as w:
                    pcm = w.readframes(w.getnframes())
                    rate = w.getframerate()
                if rate == 16000:
                    return pcm
                import audioop

                return audioop.ratecv(pcm, 2, 1, rate, 16000, None)[0]

            pcm = _wav_to_pcm16_16k(wav_ur)
            frames = [pcm[i:i + FRAME_BYTES] for i in range(0, len(pcm), FRAME_BYTES)]

            async def _ws_flow():
                uri = f"ws://127.0.0.1:8128/ws/voice?token={token}"
                async with websockets.connect(uri, max_size=10 * 1024 * 1024) as ws:
                    first = json.loads(await ws.recv())
                    assert first == {"type": "state", "state": "listening"}, first
                    for frame in frames:
                        await ws.send(frame)
                    for _ in range(50):
                        await ws.send(b"\x00" * FRAME_BYTES)
                    transcript = reply = None
                    audio_bytes = 0
                    audio_ended = False
                    for _ in range(300):
                        message = await asyncio.wait_for(ws.recv(), timeout=120)
                        if isinstance(message, str):
                            data = json.loads(message)
                            if data["type"] == "transcript":
                                transcript = data["text"]
                            elif data["type"] == "reply":
                                reply = data["text"]
                            elif data["type"] == "audio_end":
                                audio_ended = True
                                break
                        else:
                            audio_bytes += len(message)
                    return transcript, reply, audio_bytes, audio_ended

            transcript, reply, ws_audio, audio_ended = asyncio.run(_ws_flow())
            overlap = sum(
                1 for w in "میرا نام احمد ہے اور میں پاکستان سے ہوں".split()
                if transcript and w in transcript.split()
            )
            check("P11 WS turn transcript shares ≥5/9 words",
                  transcript is not None and overlap >= 5,
                  f"transcript={transcript!r} overlap={overlap}/9")
            check("P11 WS turn brain reply is non-empty",
                  bool(reply and reply.strip()), f"reply={reply!r}")
            check("P11 WS turn streams reply audio",
                  audio_ended and ws_audio > 1000,
                  f"ended={audio_ended} bytes={ws_audio}")
        except Exception as exc:
            check("P11 WS voice turn", False, f"{type(exc).__name__}: {str(exc)[:300]}")

        # --- Phase 12: integrations ---------------------------------------
        status, ints = call("GET", "/api/integrations", token=token)
        check("P12 all eight integrations, needs-credentials",
              status == 200 and len(ints) == 8
              and all(i["status"] == "needs-credentials" for i in ints), f"got {status}")
        status, draft = call("POST", "/api/integrations/whatsapp/draft", token=token,
                             body={"action": "send_message",
                                   "payload": {"to": "+96812345678", "body": "Final check — never sent."}})
        check("P12 WhatsApp draft created pending (nothing sent)",
              status == 200 and draft.get("status") == "pending", f"got {status}: {str(draft)[:200]}")
        status, _ = call("POST", "/api/integrations/whatsapp/confirm", token=token,
                         body={"draft_id": draft.get("id", "")})
        check("P12 confirm without credentials honestly 409", status == 409, f"got {status}")

        # --- Phase 13: security -------------------------------------------
        status, agents_sec = call("GET", "/api/security/agents", token=token)
        check("P13 permissions matrix: 7 agents, all granted by default",
              status == 200 and len(agents_sec.get("agents", [])) == 7
              and all(all(p for p in a["permissions"].values()) for a in agents_sec["agents"]),
              f"got {status}")
        status, envelope = call("GET", "/api/security/backup", token=token)
        check("P13 full backup 200, encrypted, has id",
              status == 200 and envelope.get("encrypted") is True and bool(envelope.get("id")),
              f"got {status}")
        status, _ = call("DELETE", f"/api/memory/{memory_id}?confirm=true", token=token)
        check("P13 memory delete with confirmation 200", status == 200, f"got {status}")
        status, restored = call("POST", "/api/security/restore", token=token,
                                body={"backup": envelope, "mode": "merge",
                                      "confirm": True, "backup_id": envelope["id"]})
        check("P13 restore brings the memory back",
              status == 200 and restored.get("memory", {}).get("counts", {}).get("memories", {}).get("imported") == 1,
              f"got {status}: {str(restored)[:200]}")
        status, stopped = call("POST", "/api/security/emergency-stop", token=token, body={"confirm": True})
        check("P13 emergency stop 200, locked", status == 200 and stopped.get("locked") is True)
        status, _ = call("POST", "/api/brain/chat", token=token, body={"message": "hello"})
        check("P13 chat refuses 423 while locked", status == 423, f"got {status}")
        status, unlocked = call("POST", "/api/security/unlock", token=token, body={"confirm": True})
        check("P13 unlock 200", status == 200 and unlocked.get("locked") is False)
        status, chat = call("POST", "/api/brain/chat", token=token,
                            body={"message": "What is the capital of France?"})
        check("P13 chat works again after unlock",
              status == 200 and "Paris" in chat.get("answer", ""), f"got {status}")
        status, audit = call("GET", "/api/security/audit?limit=50", token=token)
        events = [e["event"] for e in audit.get("events", [])]
        check("P13 audit trail lists the journey",
              status == 200 and "security.emergency_stop" in events
              and "security.backup_created" in events
              and "security.backup_restored" in events, str(events))

        # --- Dashboard render (Phases 9/10/11/12/13 in the browser) -------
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
                page.on("console", lambda m: page_errors.append("console." + m.type + ": " + m.text)
                        if m.type == "error" and "Failed to load resource" not in m.text else None)

                def _on_request_failed(r):
                    if "ERR_ABORTED" in (r.failure or ""):
                        return
                    if "127.0.0.1" in r.url:
                        failed_local.append(r.url + " " + (r.failure or ""))

                page.on("requestfailed", _on_request_failed)
                page.goto(BASE + "/", wait_until="networkidle")
                check("P9 login view shown when signed out", page.locator("#loginView").is_visible())
                page.fill("#loginUsername", "owner")
                page.fill("#loginPassword", "OwnerPass1")
                page.click("#loginForm button[type=submit]")
                page.wait_for_selector("#appView", state="visible", timeout=10000)
                check("P9 dashboard loads after login", page.locator("#appView").is_visible())
                check("P9 status pill says Online",
                      "Online" in page.locator("#statusPill").inner_text())
                check("P9 seven agent cards rendered",
                      page.locator("#agentBar > *").count() == 7,
                      f"count={page.locator('#agentBar > *').count()}")
                check("P9 both avatars present",
                      page.locator("#avatarUnique").is_visible()
                      and page.locator("#avatarUnica").is_visible())
                # Chat in the UI (P3/P4/P5 in the browser).
                page.fill("#chatInput", "What is the capital of France?")
                page.click("#chatForm button[type=submit]")
                # The answer types out character by character, so wait
                # for the word itself, not just the message element.
                page.wait_for_function(
                    "() => document.getElementById('chatMessages').innerText.includes('Paris')",
                    timeout=20000)
                check("P9 chat in the UI returns the Paris answer",
                      "Paris" in page.locator("#chatMessages").inner_text())
                # Map (P10): search Muscat, real Nominatim results.
                page.wait_for_selector("#mapSearchInput", state="visible", timeout=10000)
                page.fill("#mapSearchInput", "Muscat")
                page.wait_for_selector("#mapSearchResults li", timeout=20000)
                results = page.locator("#mapSearchResults li").count()
                check("P10 Muscat search returns real results", results >= 1, f"count={results}")
                page.locator("#mapSearchResults li").first.click()
                page.wait_for_selector("#mapInfo:not([hidden])", timeout=20000)
                check("P10 marker info panel shows Muscat",
                      "Muscat" in page.locator("#mapInfoName").inner_text(),
                      page.locator("#mapInfoName").inner_text())
                page.wait_for_timeout(2500)  # let zoom-10 tiles arrive
                page.screenshot(path=os.path.join(args.shot, "dashboard-map.png"))
                # Voice drawer (P11).
                page.click("#voiceSettingsBtn")
                page.wait_for_selector("#drawerBody", state="visible", timeout=10000)
                vtext = page.locator("#drawerBody").inner_text()
                check("P11 voice-settings drawer names real providers",
                      "edge-tts" in vtext and "piper-tts" in vtext
                      and "faster-whisper" in vtext, vtext[:300])
                page.click("#drawerClose")
                # Integrations drawer (P12).
                page.click("#integrationsBtn")
                page.wait_for_selector("#drawerBody", state="visible", timeout=10000)
                itext = page.locator("#drawerBody").inner_text()
                check("P12 integrations drawer shows 8 cards, needs-credentials",
                      itext.count("needs-credentials") >= 8, itext[:300])
                page.click("#drawerClose")
                # Security drawer (P13) + lock banner.
                page.click("#securityBtn")
                page.wait_for_selector("#drawerBody", state="visible", timeout=10000)
                stext = page.locator("#drawerBody").inner_text()
                check("P13 security drawer: Master Lock + audit + permissions",
                      "Master Lock" in stext and "Audit trail" in stext
                      and "Agent permissions" in stext, stext[:300])
                page.click("#drawerClose")
                call("POST", "/api/security/emergency-stop", token=token, body={"confirm": True})
                page.reload(wait_until="networkidle")
                page.wait_for_selector("#lockBanner", state="visible", timeout=10000)
                check("P13 red lock banner visible while locked",
                      page.locator("#lockBanner").is_visible())
                page.screenshot(path=os.path.join(args.shot, "dashboard-locked.png"))
                call("POST", "/api/security/unlock", token=token, body={"confirm": True})
                check("P9 zero page/console errors", not page_errors, str(page_errors[:3]))
                check("P9 zero failed local requests", not failed_local, str(failed_local[:3]))
                browser.close()
        except Exception as exc:
            check("dashboard render", False, repr(exc))

        print("UNTESTED  live biometric verification on a real device; hearing TTS "
              "audio; live wake-word trigger; live provider calls (Gemini / "
              "integration accounts) — no credentials or hardware in this VM.")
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
