"""Render verification for the Phase 10 interactive world map
(Master Plan 1, plan §7).

Starts the real backend on a THROWAWAY database + throwaway workspace
profiles (never the real database), then drives the served dashboard in
headless Chromium (Playwright) through the real map flows: the map
loads, real OSM tiles arrive, "Muscat" search returns real Nominatim
results, selecting one flies the map there + drops a marker + shows
real selected-city info, zoom in/out change the zoom, reset view and
clear marker work. Records page errors and failed local requests;
exits non-zero on any failure. Tile/geocoder failures are reported
honestly with the exact error — never faked as a pass. The server is
killed and the throwaway files removed afterwards.

Chromium reaches tile/geocoder hosts through the Phase 8 egress relay
(browser/egress_relay.py) when this VM's authenticated MITM proxy is
configured — the same pattern browser/manager.py uses.

Usage:
    .venv/bin/python scripts/verify_map.py [--keep] [--shot DIR]
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
BASE = "http://127.0.0.1:8124"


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
    parser.add_argument("--shot", default="/tmp/phase10-verify", help="screenshot dir")
    args = parser.parse_args()

    tmp = tempfile.mkdtemp(prefix="phase10-verify-")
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
         "backend.main:app", "--host", "127.0.0.1", "--port", "8124"],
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

    # Egress relay for Chromium (Phase 8 pattern): Chromium cannot
    # authenticate to this VM's MITM proxy itself, so the loopback
    # relay injects the credential. Only started when needed.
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

        from playwright.sync_api import sync_playwright

        os.makedirs(args.shot, exist_ok=True)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
            context = browser.new_context(
                viewport={"width": 1440, "height": 900},
                proxy=pw_proxy,
                ignore_https_errors=ignore_https_errors,
            )
            page = context.new_page()
            page_errors: list[str] = []
            failed_local: list[str] = []
            tile_ok = 0
            tile_failed: list[str] = []
            geocoder_ok = 0
            geocoder_failed: list[str] = []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("console", lambda m: page_errors.append("console." + m.type + ": " + m.text) if m.type == "error" else None)
            def _on_request_failed(r):
                # Tiles aborted mid-flight are normal: MapLibre cancels
                # in-flight tile requests when the camera moves (flyTo /
                # zoom). Only real failures (HTTP errors, DNS, refused)
                # count against the check.
                if "ERR_ABORTED" in (r.failure or ""):
                    return
                if "127.0.0.1" in r.url:
                    failed_local.append(r.url + " :: " + (r.failure or ""))
                elif "tile.openstreetmap.org" in r.url:
                    tile_failed.append(r.url + " :: " + (r.failure or ""))
                elif "nominatim.openstreetmap.org" in r.url:
                    geocoder_failed.append(r.url + " :: " + (r.failure or ""))
            page.on("requestfailed", _on_request_failed)
            def _on_response(r):
                nonlocal tile_ok, geocoder_ok
                if "tile.openstreetmap.org" in r.url:
                    if r.status == 200:
                        tile_ok += 1
                    else:
                        tile_failed.append(f"{r.url} :: HTTP {r.status}")
                elif "nominatim.openstreetmap.org" in r.url:
                    if r.status == 200:
                        geocoder_ok += 1
                    else:
                        geocoder_failed.append(f"{r.url} :: HTTP {r.status}")
                elif "127.0.0.1" in r.url and r.status >= 400:
                    failed_local.append(f"{r.url} :: HTTP {r.status}")
            page.on("response", _on_response)

            page.goto(BASE + "/", wait_until="networkidle")
            page.click("#showRegisterBtn")
            page.fill("#regUsername", "owner")
            page.fill("#regPassword", "OwnerPass1")
            page.click("#registerForm button[type=submit]")
            page.wait_for_selector("#registerError:not([hidden])", timeout=5000)
            page.fill("#loginUsername", "owner")
            page.fill("#loginPassword", "OwnerPass1")
            page.click("#loginForm button[type=submit]")
            page.wait_for_selector("#appView:not([hidden])", timeout=8000)
            check("login via UI shows dashboard", page.locator("#appView").is_visible())

            # (a) The map loads: MapLibre canvas + load event.
            check("map container visible", page.locator("#map").is_visible())
            check("maplibre canvas present", page.locator("#map canvas.maplibregl-canvas").count() >= 1)
            try:
                page.wait_for_function(
                    "() => window.__uniqueMap && window.__uniqueMap.ready",
                    timeout=20000,
                )
                check("MapLibre 'load' event fired (map ready)", True)
            except Exception:
                check("MapLibre 'load' event fired (map ready)", False,
                      f"state={page.evaluate('() => window.__uniqueMap || null')}")
            # (b) At least one real tile image arrives. Give tiles a few
            # seconds, then judge by the count.
            deadline = time.time() + 15
            while time.time() < deadline and tile_ok == 0 and not tile_failed:
                time.sleep(0.5)
            check("at least one OSM tile loaded (HTTP 200)", tile_ok >= 1,
                  f"{tile_ok} tiles OK; failures: {'; '.join(tile_failed[:2]) or 'none'}")
            check("zero tile errors reported by the map",
                  page.evaluate("() => (window.__uniqueMap || {}).tileErrors || 0") == 0,
                  f"tileErrors={page.evaluate('() => (window.__uniqueMap || {}).tileErrors')}")

            # (c) Search "Muscat" — real Nominatim results, real selection.
            page.fill("#mapSearchInput", "Muscat")
            page.click("#mapSearchBtn")
            try:
                page.wait_for_selector("#mapSearchResults li", timeout=20000)
                check("search 'Muscat' returns results", True,
                      page.locator("#mapSearchResults li").first.inner_text()[:80])
            except Exception:
                check("search 'Muscat' returns results", False,
                      f"status line: {page.locator('#mapSearchStatus').inner_text()!r}; geocoder failures: {'; '.join(geocoder_failed[:2]) or 'none'}")
            results_text = page.locator("#mapSearchResults").inner_text()
            check("top result is Muscat, Oman",
                  ("Muscat" in results_text and "Oman" in results_text)
                  or ("مسقط" in results_text and "عمان" in results_text),
                  results_text[:120])
            page.locator("#mapSearchResults li").first.click()
            try:
                page.wait_for_function(
                    "() => window.__uniqueMap && window.__uniqueMap.marker",
                    timeout=10000,
                )
                marker = page.evaluate("() => window.__uniqueMap.marker")
                check("selecting a result drops a marker", True, str(marker))
                check("marker is Muscat (lat ~23.6, lon ~58.4)",
                      abs(marker["lat"] - 23.6) < 0.5 and abs(marker["lon"] - 58.4) < 0.5,
                      f"lat={marker['lat']}, lon={marker['lon']}")
            except Exception:
                check("selecting a result drops a marker", False,
                      f"state={page.evaluate('() => window.__uniqueMap || null')}")
            page.wait_for_selector("#mapInfo:not([hidden])", timeout=8000)
            info_text = page.locator("#mapInfo").inner_text()
            check("info panel shows real selected-city data",
                  ("Muscat" in info_text or "مسقط" in info_text)
                  and ("Oman" in info_text or "عمان" in info_text)
                  and "Latitude" in info_text,
                  info_text.replace("\n", " | ")[:200])
            # The map actually flew there — wait for the flyTo animation
            # to finish (centre near Muscat, zoom near 10) before
            # judging, and before the zoom test below.
            try:
                page.wait_for_function(
                    "() => window.__uniqueMap && Math.abs(window.__uniqueMap.center[0] - 58.4) < 1.0"
                    " && Math.abs(window.__uniqueMap.center[1] - 23.6) < 1.0"
                    " && Math.abs(window.__uniqueMap.zoom - 10) < 0.6",
                    timeout=15000,
                )
                check("map flew to Muscat", True,
                      f"center={page.evaluate('() => window.__uniqueMap.center')}")
            except Exception:
                check("map flew to Muscat", False,
                      f"state={page.evaluate('() => window.__uniqueMap')}")
            # Let the zoom-10 tiles for Muscat arrive before the shot —
            # the flyTo landing does not mean the new tiles are in yet.
            page.wait_for_timeout(4000)
            page.screenshot(path=os.path.join(args.shot, "map-muscat.png"))
            check("Muscat screenshot saved", True, os.path.join(args.shot, "map-muscat.png"))

            # (d) Zoom in/out buttons change the zoom.
            zoom_before = page.evaluate("() => window.__uniqueMap.zoom")
            page.locator(".maplibregl-ctrl-zoom-in").click()
            try:
                page.wait_for_function(
                    f"() => window.__uniqueMap && window.__uniqueMap.zoom > {zoom_before}",
                    timeout=8000,
                )
                zoom_in = page.evaluate("() => window.__uniqueMap.zoom")
                check("zoom-in button increases zoom", zoom_in > zoom_before, f"{zoom_before} -> {zoom_in}")
            except Exception:
                zoom_in = page.evaluate("() => window.__uniqueMap.zoom")
                check("zoom-in button increases zoom", False,
                      f"zoom stayed {zoom_before} -> {zoom_in}; state={page.evaluate('() => window.__uniqueMap')}")
            page.locator(".maplibregl-ctrl-zoom-out").click()
            try:
                page.wait_for_function(
                    f"() => window.__uniqueMap && window.__uniqueMap.zoom < {zoom_in}",
                    timeout=8000,
                )
                zoom_out = page.evaluate("() => window.__uniqueMap.zoom")
                check("zoom-out button decreases zoom", zoom_out < zoom_in, f"{zoom_in} -> {zoom_out}")
            except Exception:
                zoom_out = page.evaluate("() => window.__uniqueMap.zoom")
                check("zoom-out button decreases zoom", False,
                      f"zoom stayed {zoom_in} -> {zoom_out}; state={page.evaluate('() => window.__uniqueMap')}")

            # Reset view + clear marker.
            page.click("#mapResetBtn")
            try:
                page.wait_for_function(
                    "() => window.__uniqueMap && Math.abs(window.__uniqueMap.zoom - 2) < 0.6",
                    timeout=10000,
                )
                check("reset view returns to world zoom ~2", True,
                      f"zoom={page.evaluate('() => window.__uniqueMap.zoom')}")
            except Exception:
                check("reset view returns to world zoom ~2", False,
                      f"zoom={page.evaluate('() => window.__uniqueMap.zoom')}")
            page.click("#mapClearBtn")
            try:
                # NOTE: wait_for_selector defaults to state="visible", so
                # it can never match a [hidden] element — poll the
                # property instead.
                page.wait_for_function("() => document.querySelector('#mapInfo').hidden", timeout=5000)
                check("clear marker hides the info panel", page.locator("#mapInfo").is_hidden())
            except Exception:
                check("clear marker hides the info panel", False,
                      f"info visible; state={page.evaluate('() => window.__uniqueMap')}")
            check("clear marker removes the marker",
                  page.evaluate("() => window.__uniqueMap.marker") is None)

            page.screenshot(path=os.path.join(args.shot, "map.png"))
            check("screenshot saved", True, os.path.join(args.shot, "map.png"))
            check("zero page errors", not page_errors, "; ".join(page_errors[:3]))
            check("zero failed local requests", not failed_local, "; ".join(failed_local[:3]))
            check("zero failed tile requests", not tile_failed, "; ".join(tile_failed[:3]))
            check("zero failed geocoder requests", not geocoder_failed, "; ".join(geocoder_failed[:3]))
            check("geocoder answered at least once", geocoder_ok >= 1, f"{geocoder_ok} OK")
            browser.close()
    finally:
        server.send_signal(signal.SIGTERM)
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
        if relay is not None:
            relay.stop()
        if not args.keep:
            shutil.rmtree(tmp, ignore_errors=True)

    print("\n".join(checks))
    print(f"\n{len(checks) - len(failures)}/{len(checks)} checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
