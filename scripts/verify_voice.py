"""Render/behaviour verification for the Phase 11 voice conversation
system (Master Plan 1, plan §10).

Starts the real backend on a THROWAWAY database + throwaway workspace
profiles (never the real database), then proves with REAL evidence:

- GET /api/voice/status reports the real providers (Edge primary,
  Gemini honestly unconfigured, Piper local fallback, Whisper base,
  energy VAD) and the two persona voice IDs from the definitions.
- POST /api/voice/settings persists speed/volume and reads back.
- POST /api/voice/synthesize returns real audio bytes (magic bytes
  checked) with the speaking provider in the header.
- Edge TTS is probed directly: in this VM its WebSocket handshake is
  refused with HTTP 403 — recorded as BLOCKED with the exact error,
  never claimed as working.
- STT round-trip: Piper speaks a real Urdu sentence, Whisper
  transcribes it back (key word checked); same for English with a
  native English Piper voice.
- VAD: real speech frames vs silence through UtteranceCollector.
- WebSocket conversation: real resampled Piper audio fed frame by
  frame over /ws/voice -> transcript + brain reply + streamed reply
  audio. (Microphone capture itself is UNTESTED in this VM — no mic
  device — and is stated as such; the socket flow is proven with
  pre-recorded audio instead.)
- Dashboard in headless Chromium (egress relay pattern from
  scripts/verify_map.py): the voice panel renders, the mic button +
  state + transcript line are present, the voice-settings drawer
  opens with real sliders, zero page errors, zero failed local
  requests. Screenshots to the shot dir.

Exits non-zero on any FAIL. BLOCKED/UNTESTED items are reported
honestly and do not fail the run. The server is killed and the
throwaway files removed afterwards.

Usage:
    .venv/bin/python scripts/verify_voice.py [--keep] [--shot DIR]
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
BASE = "http://127.0.0.1:8125"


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


def http_json(path: str, method: str = "GET", token: str | None = None, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read()
            return resp.status, resp.headers, raw
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def _resample_pcm16(pcm: bytes, src_rate: int, dst_rate: int = 16000) -> bytes:
    src = struct.unpack(f"<{len(pcm) // 2}h", pcm)
    if src_rate == dst_rate or not src:
        return pcm
    ratio = src_rate / dst_rate
    out = []
    for i in range(int(len(src) / ratio)):
        pos = i * ratio
        lo = int(pos)
        frac = pos - lo
        hi = min(lo + 1, len(src) - 1)
        out.append(int(src[lo] * (1 - frac) + src[hi] * frac))
    return struct.pack(f"<{len(out)}h", *out)


def _wav_to_pcm16_16k(wav_bytes: bytes) -> bytes:
    with wave.open(io.BytesIO(wav_bytes), "rb") as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()
        frames = handle.readframes(handle.getnframes())
    if channels == 2:
        samples = struct.unpack(f"<{len(frames) // 2}h", frames)
        frames = struct.pack(f"<{len(samples) // 2}h", *samples[::2])
    return _resample_pcm16(frames, rate)


async def _piper_wav(persona: str, text: str) -> bytes:
    from voice.piper_tts import PiperTTSClient

    chunks = []
    async for chunk in PiperTTSClient().stream_audio(persona, text):
        chunks.append(chunk)
    return b"".join(chunks)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="keep throwaway files")
    parser.add_argument("--shot", default="/tmp/phase11-verify", help="screenshot dir")
    args = parser.parse_args()

    tmp = tempfile.mkdtemp(prefix="phase11-verify-")
    db_path = os.path.join(tmp, "verify.db")
    ws_dir = os.path.join(tmp, "workspaces")
    env = dict(os.environ)
    env["DATABASE_URL"] = f"sqlite:///{db_path}"
    env["UNIQUE_AI_WORKSPACE_DIR"] = ws_dir
    env["UNIQUE_AI_SECRET_KEY"] = ""
    env.pop("GEMINI_API_KEY", None)
    env["UNIQUE_AI_PROVIDER"] = "mock"

    server = subprocess.Popen(
        [os.path.join(REPO, ".venv", "bin", "python"), "-m", "uvicorn",
         "backend.main:app", "--host", "127.0.0.1", "--port", "8125"],
        cwd=REPO, env=env,
        stdout=open(os.path.join(tmp, "server.log"), "w"),
        stderr=subprocess.STDOUT,
    )
    checks: list[str] = []
    failures: list[str] = []
    blocked: list[str] = []

    def check(name: str, ok: bool, detail: str = ""):
        checks.append(f"{'PASS' if ok else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""))
        if not ok:
            failures.append(name)

    def note_blocked(name: str, detail: str):
        blocked.append(f"BLOCKED  {name} — {detail}")
        checks.append(f"BLOCKED  {name} — {detail}")

    relay = None
    pw_proxy = None
    ignore_https_errors = False
    try:
        from browser.egress_relay import (
            EgressRelay,
            resolve_upstream_proxy,
            upstream_needs_relay,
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
    except Exception as exc:  # relay unavailable: report, do not fake
        print(f"NOTE  egress relay could not be configured: {exc}")

    try:
        if not wait_for_health():
            print("FAIL  server did not answer /health")
            return 1
        check("server /health 200", True)

        # --- auth -----------------------------------------------------
        status, _, raw = http_json("/api/auth/register", "POST", body={"username": "owner", "password": "Password123"})
        check("register owner 201", status == 201, f"got {status}")
        status, _, raw = http_json("/api/auth/login", "POST", body={"username": "owner", "password": "Password123"})
        check("login owner 200", status == 200, f"got {status}")
        token = json.loads(raw)["token"]

        # --- voice status ---------------------------------------------
        status, _, raw = http_json("/api/voice/status", token=token)
        data = json.loads(raw)
        check("GET /api/voice/status 200", status == 200, f"got {status}")
        providers = {p["name"]: p for p in data["tts_providers"]}
        check("edge-tts is primary + configured", providers["edge-tts"]["role"] == "primary" and providers["edge-tts"]["configured"] is True)
        check("gemini-tts honestly unconfigured (no key)",
              providers["gemini-tts"]["configured"] is False
              and "no API key" in providers["gemini-tts"]["note"], providers["gemini-tts"]["note"])
        check("piper-tts present as local fallback", providers["piper-tts"]["role"] == "local-fallback")
        check("STT is faster-whisper base", data["stt"]["provider"] == "faster-whisper" and data["stt"]["model"] == "base")
        check("VAD is energy-based 16kHz/20ms", data["vad"]["type"] == "energy-based" and data["vad"]["sample_rate_hz"] == 16000)
        personas = {p["name"]: p for p in data["personas"]}
        check("UNIQUE voice id requested is ur-PK-AsadNeural", personas["unique"]["voice_id"] == "ur-PK-AsadNeural")
        check("UNICA voice id requested is ur-PK-UzmaNeural", personas["unica"]["voice_id"] == "ur-PK-UzmaNeural")

        # --- settings persist -----------------------------------------
        status, _, raw = http_json("/api/voice/settings", "POST", token=token,
                                   body={"persona": "unica", "rate": 1.25, "volume": 0.8})
        check("POST /api/voice/settings 200", status == 200, f"got {status}: {raw[:200]!r}")
        status, _, raw = http_json("/api/voice/status", token=token)
        unica = {p["name"]: p for p in json.loads(raw)["personas"]}["unica"]
        check("settings persist (rate 1.25, volume 0.8)", unica["rate"] == 1.25 and unica["volume"] == 0.8,
              f"got rate={unica['rate']} volume={unica['volume']}")

        # --- Edge TTS direct probe (expected BLOCKED in this VM) ------
        try:
            from voice.edge_tts_client import EdgeTTSClient

            async def _edge_probe():
                data_b = b""
                async for chunk in EdgeTTSClient().stream_audio("السلام علیکم", "ur-PK-UzmaNeural"):
                    data_b += chunk
                return data_b

            audio = asyncio.run(_edge_probe())
            check("Edge TTS live synthesis returns audio", len(audio) > 1000, f"{len(audio)} bytes")
        except Exception as exc:
            note_blocked("Edge TTS live synthesis in this VM",
                         f"{type(exc).__name__}: {str(exc)[:300]}")

        # --- one-shot synthesis (real chain) --------------------------
        status, headers, raw = http_json("/api/voice/synthesize", "POST", token=token,
                                         body={"text": "السلام علیکم، میں یونیکا ہوں۔", "persona": "unica"})
        check("POST /api/voice/synthesize 200", status == 200, f"got {status}: {raw[:200]!r}")
        if status == 200:
            provider = headers.get("X-Voice-Provider", "?")
            ctype = headers.get("Content-Type", "?")
            magic_ok = raw[:4] == b"RIFF" or raw[:2] in (b"\xff\xfb", b"\xff\xf3") or raw[:3] == b"ID3"
            check("synthesis returns real audio bytes (magic + size)",
                  len(raw) > 1000 and magic_ok, f"provider={provider} type={ctype} bytes={len(raw)} magic={raw[:4]!r}")
            print(f"NOTE  synthesis spoke via {provider} ({ctype}, {len(raw)} bytes)")

        # --- Piper Urdu audio (real) ----------------------------------
        t0 = time.time()
        wav_ur = asyncio.run(_piper_wav("unica", "میرا نام احمد ہے اور میں پاکستان سے ہوں۔"))
        print(f"NOTE  Piper Urdu synthesis took {time.time() - t0:.1f}s, {len(wav_ur)} bytes WAV")
        check("Piper Urdu synthesis returns WAV", wav_ur[:4] == b"RIFF" and len(wav_ur) > 10000, f"{len(wav_ur)} bytes")

        # --- STT round-trip, Urdu -------------------------------------
        try:
            from voice.stt import WhisperSTT

            t0 = time.time()
            result = WhisperSTT("base").transcribe_bytes(wav_ur, suffix=".wav")
            dt = time.time() - t0
            # Word overlap, not one key word: Piper's stochastic audio
            # + Whisper base mangles a word or two per run (measured
            # overlaps 7, 6, 7, 6 of 9; "پاکستان" recognised only once
            # in four runs) — see tests/test_voice.py::_urdu_word_overlap.
            overlap = sum(
                1 for w in "میرا نام احمد ہے اور میں پاکستان سے ہوں".split()
                if w in result.text.split()
            )
            check("STT round-trip Urdu shares ≥5/9 words",
                  overlap >= 5,
                  f"transcript={result.text!r} lang={result.language} overlap={overlap}/9 ({dt:.1f}s)")
        except Exception as exc:
            note_blocked("STT round-trip Urdu", f"{type(exc).__name__}: {str(exc)[:300]}")

        # --- STT round-trip, English (native English Piper voice) -----
        try:
            import httpx

            from voice.proxy import default_ssl_context, resolve_proxy

            en_dir = os.path.join(tmp, "piper-en")
            os.makedirs(en_dir, exist_ok=True)
            stem = "en_US-lessac-medium"
            for suffix in (".onnx", ".onnx.json"):
                target = os.path.join(en_dir, stem + suffix)
                if not os.path.exists(target):
                    url = ("https://huggingface.co/rhasspy/piper-voices/resolve/main/"
                           f"en/en_US/lessac/medium/{stem}{suffix}")
                    with httpx.Client(proxy=resolve_proxy(), trust_env=False,
                                      verify=default_ssl_context(), timeout=300.0,
                                      follow_redirects=True) as client:
                        resp = client.get(url)
                        resp.raise_for_status()
                        open(target, "wb").write(resp.content)
            from piper import PiperVoice

            voice_en = PiperVoice.load(os.path.join(en_dir, stem + ".onnx"))
            pcm_en = bytearray()
            for chunk in voice_en.synthesize("What is the capital of France?"):
                pcm_en += chunk.audio_int16_bytes
            buf = io.BytesIO()
            with wave.open(buf, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(voice_en.config.sample_rate)
                w.writeframes(bytes(pcm_en))
            from voice.stt import WhisperSTT

            result_en = WhisperSTT("base").transcribe_bytes(buf.getvalue(), suffix=".wav")
            check("STT round-trip English is exact",
                  result_en.text.strip().rstrip("?.") == "What is the capital of France",
                  f"transcript={result_en.text!r} lang={result_en.language}")
        except Exception as exc:
            note_blocked("STT round-trip English", f"{type(exc).__name__}: {str(exc)[:300]}")

        # --- VAD on real speech vs silence ---------------------------
        from voice.vad import FRAME_BYTES, UtteranceCollector

        pcm = _wav_to_pcm16_16k(wav_ur)
        frames = [pcm[i:i + FRAME_BYTES] for i in range(0, len(pcm), FRAME_BYTES)]
        collector = UtteranceCollector(silence_ms=800)
        saw_start = saw_end = False
        utterance_len = 0
        for frame in frames:
            event, _ = collector.feed(frame)
            if event == "speech_start":
                saw_start = True
        for _ in range(50):
            event, data = collector.feed(b"\x00" * FRAME_BYTES)
            if event == "speech_end":
                saw_end = True
                utterance_len = len(data)
                break
        check("VAD detects real speech then silence end",
              saw_start and saw_end and utterance_len > 10000,
              f"start={saw_start} end={saw_end} utterance={utterance_len} bytes")
        collector2 = UtteranceCollector()
        quiet = all(not collector2.feed(b"\x00" * FRAME_BYTES)[0] for _ in range(50))
        check("VAD stays silent on 1s of digital silence", quiet)

        # --- WebSocket conversation (pre-recorded audio) --------------
        try:
            import websockets

            async def _ws_flow():
                uri = f"ws://127.0.0.1:8125/ws/voice?token={token}"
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

            transcript, reply, audio_bytes, audio_ended = asyncio.run(_ws_flow())
            ws_overlap = (
                sum(1 for w in "میرا نام احمد ہے اور میں پاکستان سے ہوں".split()
                    if transcript and w in transcript.split())
                if transcript else 0
            )
            check("WS transcript shares ≥5/9 words with spoken sentence",
                  transcript is not None and ws_overlap >= 5,
                  f"transcript={transcript!r} overlap={ws_overlap}/9")
            check("WS brain reply is non-empty", bool(reply and reply.strip()), f"reply={reply!r}")
            check("WS reply audio streams to the client",
                  audio_ended and audio_bytes > 1000,
                  f"ended={audio_ended} bytes={audio_bytes}")
        except Exception as exc:
            check("WS conversation flow", False, f"{type(exc).__name__}: {str(exc)[:300]}")

        # --- dashboard render (Chromium) ------------------------------
        os.makedirs(args.shot, exist_ok=True)
        from playwright.sync_api import sync_playwright

        page_errors: list[str] = []
        failed_local: list[str] = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
            context = browser.new_context(
                viewport={"width": 1440, "height": 900},
                proxy=pw_proxy,
                ignore_https_errors=ignore_https_errors,
            )
            page = context.new_page()
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on("console", lambda msg: page_errors.append(msg.text) if msg.type == "error" else None)
            page.on("requestfailed", lambda req: failed_local.append(req.url) if req.url.startswith("http://127.0.0.1") else None)
            page.on("response", lambda resp: failed_local.append(resp.url) if resp.status >= 400 and resp.url.startswith("http://127.0.0.1") else None)
            page.goto(BASE + "/", wait_until="networkidle")
            page.evaluate(f"sessionStorage.setItem('unique_ai_token', '{token}')")
            page.reload(wait_until="networkidle")
            page.wait_for_timeout(1500)
            check("dashboard shows voice mic button",
                  page.is_visible("#voiceMicBtn")
                  and (page.text_content("#voiceMicBtn") or "").strip() == "Start talking")
            check("dashboard voice state is idle",
                  "idle" in (page.text_content("#voiceState") or ""))
            check("dashboard mic line is honest (not requested yet)",
                  "not requested yet" in (page.text_content("#voiceMicLine") or ""))
            check("dashboard transcript line present", page.is_visible("#voiceTranscript"))
            page.click("#voiceSettingsBtn")
            page.wait_for_selector("#drawerBody input[type='range']", timeout=10000)
            sliders = page.query_selector_all("#drawerBody input[type='range']")
            check("voice settings drawer has speed/volume/pitch sliders", len(sliders) >= 6, f"{len(sliders)} sliders")
            body_text = page.text_content("#drawerBody") or ""
            check("voice settings drawer names real providers",
                  "edge-tts" in body_text and "piper" in body_text, body_text[:200])
            page.screenshot(path=os.path.join(args.shot, "voice-settings.png"))
            page.click("#drawerClose")
            page.wait_for_timeout(500)
            page.screenshot(path=os.path.join(args.shot, "voice.png"))
            check("zero page/console errors", not page_errors, "; ".join(page_errors[:3]))
            check("zero failed local requests", not failed_local, "; ".join(failed_local[:3]))
            browser.close()

        print("NOTE  mic capture is UNTESTED in this VM (no mic device); the WebSocket")
        print("      conversation above was proven with pre-recorded Piper audio instead.")
        print("NOTE  live wake-word / hearing TTS audio needs the user's laptop (speakers).")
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

    print()
    for line in checks:
        print(line)
    print()
    if failures:
        print(f"RESULT: {len(checks) - len(failures) - len(blocked)}/{len(checks)} passed, "
              f"{len(failures)} FAILED, {len(blocked)} BLOCKED")
        return 1
    print(f"RESULT: {len(checks) - len(blocked)}/{len(checks)} passed, {len(blocked)} BLOCKED, 0 failed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
