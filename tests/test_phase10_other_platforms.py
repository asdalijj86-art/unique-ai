"""Master Plan 2 v3, Phase 10 tests — Windows, Chromebook and other
platform compatibility (v3 §19 + §26 phase 10, amendments §A/§E-7).

Covers the test-matrix entries Phase 10 builds:
- T-1 Platform compatibility: the corrected §19 order (Chromebook
  PWA FIRST), per-platform status/route, detection matrix
  (user-agent + Electron environment), Windows 7 exclusion, the
  light-web fallback for Windows 10 / 8/8.1, and the Electron
  version record (35.7.5 adopted for the Linux build only — the
  version actually launched and smoke-tested here; never a version
  that was not tested).
- T-26 Sizes: five numbers per platform (download package,
  installed base app, optional voice models, full offline models,
  post-update storage), each with an honest status — measured,
  documented, untested or not-applicable. Untested is a result,
  never a hidden gap.
- T-37 Chromebook PWA: manifest validity (name, display
  standalone, start_url, scope, real 192/512 icons), service-worker
  offline cache (shell cached, API network-first with an honest
  503 offline fallback), beforeinstallprompt handling in app.js,
  and the drawer stating plainly that no Electron is required on
  the Chromebook.
- Mobile future (v3 §19/§25): responsive layout (viewport meta +
  small-screen media queries), versioned /api/v1 API, no mobile
  blockers — recorded as future-stage, NOT shipped.
- T-10 (security on the platform build): no secrets in client code
  (scripts/scan_client_secrets.py clean — the new drawer adds no
  secret), and the platform surface is read-only (no mutation
  endpoint exists to lock).

No old test file is modified. Live-browser checks (service-worker
registration, offline shell, Electron launch) run in the live-check
scripts under ~/workspace/.tmp-phase10-verify/, not here — this
file asserts the code and the served surface.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from platforms import PLATFORMS, get_platform, platform_order
from platforms.detection import WINDOWS_10_11, detect_platform
from platforms.electron import ELECTRON_RECORD, installed_electron_version
from platforms.sizes import measure_sizes

REPO = Path(__file__).resolve().parent.parent


# ----------------------------------------------------------------------
# helpers (same small set as tests/test_phase9_integrations_security.py)
# ----------------------------------------------------------------------


def _register_and_login(client, username="owner", password="Password123"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


CROS_UA = (
    "Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
WIN10_11_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
WIN8_UA = (
    "Mozilla/5.0 (Windows NT 6.3; WOW64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
WIN7_UA = (
    "Mozilla/5.0 (Windows NT 6.1; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
MAC_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
LINUX_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
ANDROID_UA = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
)
IOS_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Mobile/15E148 Safari/604.1"
)


# ----------------------------------------------------------------------
# T-1 — detection matrix (platforms/detection.py)
# ----------------------------------------------------------------------


def test_detect_chromebook_pwa_from_cros_ua():
    result = detect_platform(CROS_UA)
    assert result["platform_id"] == "chromebook-pwa"
    assert result["confidence"] == "high"
    assert result["electron"] is False
    assert "no Electron is required" in result["note"]


def test_detect_windows_10_11_is_ambiguous_not_a_guess():
    # NT 10.0 covers BOTH Windows 10 and 11 — the UA cannot tell
    # them apart, so detection must NOT guess one of the two.
    result = detect_platform(WIN10_11_UA)
    assert result["platform_id"] == WINDOWS_10_11
    assert set(result["ambiguity"]) == {"windows-10", "windows-11"}
    assert "cannot tell" in result["note"]


def test_detect_windows_8_and_windows_7():
    assert detect_platform(WIN8_UA)["platform_id"] == "windows-8"
    win7 = detect_platform(WIN7_UA)
    assert win7["platform_id"] == "windows-7"
    assert "excluded" in win7["note"]


def test_detect_macos_linux_web_routes():
    assert detect_platform(MAC_UA)["platform_id"] == "macos"
    assert detect_platform(MAC_UA)["route"] == "pwa"  # browser, not the Electron build
    assert detect_platform(LINUX_UA)["platform_id"] == "linux"
    assert detect_platform(LINUX_UA)["route"] == "pwa"


def test_detect_mobile_future_stage():
    android = detect_platform(ANDROID_UA)
    assert android["platform_id"] == "mobile-android"
    assert android["route"] == "future"
    ios = detect_platform(IOS_UA)
    assert ios["platform_id"] == "mobile-ios"
    assert ios["route"] == "future"


def test_detect_unknown_ua_falls_back_to_web_pwa():
    result = detect_platform("SomeUnknownBrowser/1.0")
    assert result["platform_id"] == "web-pwa"
    assert result["confidence"] == "low"
    assert detect_platform(None)["platform_id"] == "web-pwa"
    assert detect_platform("")["platform_id"] == "web-pwa"


def test_detect_electron_environment():
    # On win32 the Electron build IS the Windows 11 build — Windows
    # 10 uses light web, never Electron — so win32 maps to windows-11.
    win = detect_platform(WIN10_11_UA, electron_platform="win32", electron_version="35.7.5")
    assert win["platform_id"] == "windows-11"
    assert win["electron"] is True
    assert win["electron_version"] == "35.7.5"
    assert win["confidence"] == "high"
    assert detect_platform(MAC_UA, electron_platform="darwin")["platform_id"] == "macos"
    assert detect_platform(LINUX_UA, electron_platform="linux")["platform_id"] == "linux"


def test_detect_electron_ua_token_windows_is_still_ambiguous():
    ua = WIN10_11_UA.replace("Chrome/120.0.0.0", "Electron/35.7.5 Chrome/120.0.0.0")
    result = detect_platform(ua)
    assert result["platform_id"] == WINDOWS_10_11
    assert result["electron"] is True


# ----------------------------------------------------------------------
# T-1 — corrected §19 order + per-platform status (platforms/matrix.py)
# ----------------------------------------------------------------------


def test_platform_order_is_chromebook_first():
    order = platform_order()
    assert order[0] == "chromebook-pwa"
    assert order[1] == "web-pwa"
    assert order[2] == "windows-11"
    assert order[3] == "macos"
    assert order[4] == "linux"
    assert order[5] == "windows-10"
    assert order[6] == "windows-8"
    assert order[7] == "mobile-android"
    assert order[8] == "mobile-ios"
    assert order[-1] == "windows-7"  # excluded, last


def test_matrix_entries_match_their_order():
    ids = [entry["id"] for entry in PLATFORMS]
    assert ids == platform_order()
    assert PLATFORMS[0]["primary"] is True
    assert PLATFORMS[0]["electron_required"] is False


def test_windows_7_excluded_everywhere():
    entry = get_platform("windows-7")
    assert entry is not None
    assert entry["status"] == "excluded"
    assert entry["route"] == "none"
    assert entry["install_steps"] == []
    assert entry["verified"] == "excluded"
    assert get_platform("windows-7")["name"].startswith("Windows 7")


def test_windows_10_and_8_are_light_web_not_electron():
    for pid in ("windows-10", "windows-8"):
        entry = get_platform(pid)
        assert entry["status"] == "light-web"
        assert entry["route"] == "light-web"
        assert entry["electron_required"] is False
        assert "Chrome" in entry["browser_floor"]


def test_chromebook_pwa_needs_no_electron():
    entry = get_platform("chromebook-pwa")
    assert entry["status"] == "supported"
    assert entry["electron_required"] is False
    assert "no Electron" in entry["summary"]
    assert "Crostini" in entry["summary"]


def test_mobile_is_future_not_shipped():
    for pid in ("mobile-android", "mobile-ios"):
        entry = get_platform(pid)
        assert entry["status"] == "future"
        assert "NOT shipped" in entry["summary"]


def test_get_platform_unknown_is_none():
    assert get_platform("windows-95") is None
    assert get_platform("") is None


# ----------------------------------------------------------------------
# T-1 — /api/v1/platforms/* surface
# ----------------------------------------------------------------------


def test_v1_platforms_list_in_corrected_order(client):
    headers = _owner_headers(client)
    resp = client.get("/api/v1/platforms", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["order"] == platform_order()
    assert [entry["id"] for entry in body["platforms"]] == platform_order()
    assert body["platforms"][0]["id"] == "chromebook-pwa"
    assert "Chromebook PWA first" in body["note"]


def test_v1_platforms_requires_auth(client):
    assert client.get("/api/v1/platforms").status_code == 401


def test_v1_platform_detail_and_windows_7_excluded_not_404(client):
    headers = _owner_headers(client)
    detail = client.get("/api/v1/platforms/windows-11", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["status"] == "supported"
    assert detail.json()["route"] == "electron"
    # Windows 7 is EXCLUDED, not unknown — it answers 200, not 404.
    win7 = client.get("/api/v1/platforms/windows-7", headers=headers)
    assert win7.status_code == 200
    assert win7.json()["status"] == "excluded"
    assert client.get("/api/v1/platforms/windows-95", headers=headers).status_code == 404


def test_v1_platform_install_guidance(client):
    headers = _owner_headers(client)
    chromebook = client.get("/api/v1/platforms/chromebook-pwa/install", headers=headers)
    assert chromebook.status_code == 200
    body = chromebook.json()
    assert body["electron_required"] is False
    assert any("Install UNIQUE AI" in step for step in body["install_steps"])
    win10 = client.get("/api/v1/platforms/windows-10/install", headers=headers)
    assert win10.json()["status"] == "light-web"
    assert win10.json()["electron_required"] is False
    assert client.get("/api/v1/platforms/nope/install", headers=headers).status_code == 404


def test_v1_platform_detect_live(client):
    headers = _owner_headers(client)
    cros = client.get(
        "/api/v1/platforms/detect", headers={**headers, "User-Agent": CROS_UA}
    )
    assert cros.status_code == 200
    assert cros.json()["platform_id"] == "chromebook-pwa"
    win = client.get(
        "/api/v1/platforms/detect", headers={**headers, "User-Agent": WIN10_11_UA}
    )
    assert win.json()["platform_id"] == WINDOWS_10_11
    electron = client.get(
        "/api/v1/platforms/detect?electron_platform=win32&electron_version=35.7.5",
        headers=headers,
    )
    assert electron.json()["platform_id"] == "windows-11"
    assert electron.json()["electron_version"] == "35.7.5"


def test_v1_electron_record(client):
    headers = _owner_headers(client)
    resp = client.get("/api/v1/platforms/electron", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["version"] == "35.7.5"
    assert body["installed_version"] == installed_electron_version()
    assert body["installed_matches_record"] is True
    assert "Linux build" in body["decision"]
    assert "NOT declared final" in body["decision"]
    assert "UNTESTED" in body["evidence"]["windows_11"]
    assert "CANNOT be built on Linux" in body["evidence"]["macos"]


def test_installed_electron_version_is_read_not_guessed():
    assert installed_electron_version() == "35.7.5"
    assert installed_electron_version("/nonexistent") is None
    assert ELECTRON_RECORD["version"] == installed_electron_version()


# ----------------------------------------------------------------------
# T-26 — sizes: five numbers per platform, honest status each
# ----------------------------------------------------------------------

SIZE_KEYS = (
    "download_package",
    "installed_base",
    "optional_voice_models",
    "full_offline_models",
    "post_update_storage",
)
STATUSES = {"measured", "documented", "untested", "not-applicable"}


def test_sizes_have_all_five_numbers_for_every_platform():
    sizes = measure_sizes()
    assert set(sizes) == set(platform_order())
    for pid, numbers in sizes.items():
        assert set(numbers) == set(SIZE_KEYS), pid
        for key, value in numbers.items():
            assert value["status"] in STATUSES, (pid, key)
            assert value["note"], (pid, key)
            if value["status"] == "measured":
                assert value["mb"] is not None and value["mb"] > 0, (pid, key)
            else:
                assert value["mb"] is None or value["mb"] > 0, (pid, key)


def test_sizes_pwa_and_linux_are_measured():
    sizes = measure_sizes()
    for pid in ("chromebook-pwa", "web-pwa"):
        assert sizes[pid]["download_package"]["status"] == "measured"
        assert sizes[pid]["download_package"]["mb"] > 0
        assert sizes[pid]["installed_base"]["status"] == "measured"
    assert sizes["linux"]["installed_base"]["status"] == "measured"
    assert sizes["linux"]["installed_base"]["mb"] > 100  # real Electron runtime
    assert sizes["linux"]["installed_base"]["mb"] < 1000  # §21 <1 GB target, measured


def test_sizes_post_update_storage_is_untested_everywhere():
    sizes = measure_sizes()
    for pid, numbers in sizes.items():
        if pid == "windows-7":
            continue
        assert numbers["post_update_storage"]["status"] == "untested", pid
        assert numbers["full_offline_models"]["status"] == "untested", pid


def test_sizes_light_web_has_no_package_and_win7_is_all_na():
    sizes = measure_sizes()
    for pid in ("windows-10", "windows-8"):
        assert sizes[pid]["download_package"]["status"] == "not-applicable"
        assert sizes[pid]["installed_base"]["status"] == "not-applicable"
    for value in sizes["windows-7"].values():
        assert value["status"] == "not-applicable"


def test_sizes_macos_download_is_measured_via_zip_dmg_unbuilt():
    # The .zip DOES build on Linux (103.6 MB full .app, contents
    # verified); only the .dmg cannot be built here (macOS-only sips).
    sizes = measure_sizes()
    assert sizes["macos"]["download_package"]["status"] == "measured"
    assert sizes["macos"]["download_package"]["mb"] > 100
    assert ".zip" in sizes["macos"]["download_package"]["note"]
    assert sizes["macos"]["installed_base"]["status"] == "untested"
    assert "real Mac" in sizes["macos"]["installed_base"]["note"]


def test_sizes_windows_11_installer_is_untested_here():
    # The win-unpacked dir build succeeds, but no NSIS installer
    # exists (needs 32-bit Wine — see documentation/platforms.md),
    # so the download package is honestly untested, never a stub.
    sizes = measure_sizes()
    assert sizes["windows-11"]["download_package"]["status"] == "untested"
    assert sizes["windows-11"]["installed_base"]["status"] == "untested"


def test_v1_platform_sizes_endpoint(client):
    headers = _owner_headers(client)
    resp = client.get("/api/v1/platforms/linux/sizes", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body["sizes"]) == set(SIZE_KEYS)
    assert body["sizes"]["installed_base"]["status"] == "measured"
    assert client.get("/api/v1/platforms/nope/sizes", headers=headers).status_code == 404
    # Every platform's sizes endpoint answers (even excluded Win 7).
    win7 = client.get("/api/v1/platforms/windows-7/sizes", headers=headers)
    assert win7.status_code == 200
    assert all(v["status"] == "not-applicable" for v in win7.json()["sizes"].values())


# ----------------------------------------------------------------------
# T-37 — Chromebook PWA: manifest, service worker, install prompt
# ----------------------------------------------------------------------


def test_manifest_is_valid_and_chromebook_first():
    manifest = json.loads((REPO / "frontend" / "manifest.webmanifest").read_text())
    assert manifest["name"] == "UNIQUE AI"
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "/"
    assert manifest["scope"] == "/"
    icons = {icon["sizes"]: icon for icon in manifest["icons"]}
    assert "192x192" in icons and "512x512" in icons
    for sizes, icon in icons.items():
        path = REPO / "frontend" / icon["src"].lstrip("/")
        assert path.exists(), path
        assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        assert icon["type"] == "image/png"


def test_manifest_icons_are_really_the_right_size():
    pytest.importorskip("PIL")
    from PIL import Image

    for name, expected in (("icon-192.png", (192, 192)), ("icon-512.png", (512, 512))):
        with Image.open(REPO / "frontend" / "icons" / name) as img:
            assert img.size == expected, name
            assert img.format == "PNG"


def test_service_worker_caches_shell_and_fails_api_honestly():
    sw = (REPO / "frontend" / "sw.js").read_text()
    assert "unique-ai-shell-v1" in sw
    for asset in ("/", "/app.js", "/styles.css", "/manifest.webmanifest"):
        assert f'"{asset}"' in sw
    assert "caches.open" in sw and "skipWaiting" in sw
    # API is network-first with an honest 503 offline fallback —
    # never a fake success.
    assert "status: 503" in sw
    assert "Offline" in sw


def test_manifest_and_sw_are_served(client):
    headers = _owner_headers(client)
    manifest = client.get("/manifest.webmanifest", headers=headers)
    assert manifest.status_code == 200, manifest.text
    assert manifest.json()["name"] == "UNIQUE AI"
    sw = client.get("/sw.js", headers=headers)
    assert sw.status_code == 200, sw.text
    assert "unique-ai-shell-v1" in sw.text


def test_beforeinstallprompt_handled_in_app_js():
    text = (REPO / "frontend" / "app.js").read_text()
    assert "beforeinstallprompt" in text
    assert "deferredInstallPrompt" in text
    assert "appinstalled" in text
    # The prompt is kept for the user's own tap — never auto-fired.
    assert "promptEvent.prompt()" in text or ".prompt()" in text
    assert "openPlatforms" in text
    assert "no Electron is required on the Chromebook" in text


def test_platforms_drawer_wired_in_dashboard():
    index = (REPO / "frontend" / "index.html").read_text()
    assert 'id="platformsBtn"' in index
    assert "Platforms" in index
    app = (REPO / "frontend" / "app.js").read_text()
    assert '$("platformsBtn").addEventListener("click", openPlatforms)' in app
    assert 'api("/api/v1/platforms")' in app
    assert 'api("/api/v1/platforms/detect"' in app


# ----------------------------------------------------------------------
# Electron packaging config (deployment/electron/)
# ----------------------------------------------------------------------


def test_electron_build_targets_cover_win_mac_linux():
    pkg = json.loads((REPO / "deployment" / "electron" / "package.json").read_text())
    build = pkg["build"]
    assert build["linux"]["target"] == ["dir", "AppImage"]
    assert build["win"]["target"] == ["nsis"]
    assert build["mac"]["target"] == ["dmg", "zip"]
    assert pkg["devDependencies"]["electron"].startswith("^35.")
    assert "dist:win" in pkg["scripts"] and "dist:mac" in pkg["scripts"]
    # The packaged app must include the new platforms package.
    files_filter = build["files"][0]["filter"]
    assert "platforms/**/*" in files_filter


def test_electron_files_cover_every_package_main_imports():
    """Regression test for a real Phase 10 defect: the packaged Linux
    build could not start its backend at all — ``ModuleNotFoundError:
    No module named 'controller'`` — because backend/main.py imports
    controller/providers/studios/cloud, none of which were in the
    electron-builder files filter (stale since Plan 1, before those
    packages existed). Every top-level package main.py imports must
    be packaged, or the desktop app is dead on arrival."""
    pkg = json.loads((REPO / "deployment" / "electron" / "package.json").read_text())
    files_filter = pkg["build"]["files"][0]["filter"]
    main_text = (REPO / "backend" / "main.py").read_text()
    imported = set(re.findall(r"^from ([a-z_][a-z0-9_]*)[\s.]", main_text, re.MULTILINE))
    imported |= set(re.findall(r"^import ([a-z_][a-z0-9_]*)", main_text, re.MULTILINE))
    stdlib = {
        "asyncio", "json", "os", "shutil", "sys", "time", "typing",
        "contextlib", "datetime", "__future__",
    }
    third_party = {"fastapi", "pydantic", "sqlalchemy"}
    repo_packages = {
        name for name in imported - stdlib - third_party
        if (REPO / name).is_dir() and (REPO / name / "__init__.py").exists()
    }
    assert repo_packages, "no repo packages found in main.py imports — the parse broke"
    missing = [name for name in sorted(repo_packages) if f"{name}/**/*" not in files_filter]
    assert not missing, f"packages imported by backend/main.py but NOT packaged by Electron: {missing}"


def test_electron_preload_exposes_only_platform_identity():
    preload = (REPO / "deployment" / "electron" / "preload.js").read_text()
    assert "contextBridge.exposeInMainWorld" in preload
    assert '"uniqueAI"' in preload
    assert "process.platform" in preload
    assert "process.versions.electron" in preload
    # No Node access is bridged: no shell, no fs, no require of user modules.
    assert "child_process" not in preload
    assert "require(\"fs\")" not in preload


def test_electron_main_still_binds_localhost_only():
    main = (REPO / "deployment" / "electron" / "main.js").read_text()
    assert '"127.0.0.1"' in main
    assert "contextIsolation: true" in main
    assert "sandbox: true" in main
    assert "nodeIntegration: false" in main


# ----------------------------------------------------------------------
# Mobile future — mobile-ready architecture, NOT shipped (v3 §19/§25)
# ----------------------------------------------------------------------


def test_mobile_ready_responsive_layout():
    index = (REPO / "frontend" / "index.html").read_text()
    assert 'name="viewport"' in index
    css = (REPO / "frontend" / "styles.css").read_text()
    assert "@media (max-width: 640px)" in css
    assert "@media (max-width: 1100px)" in css
    # No fixed desktop-only width that would break small screens.
    assert "width: 1440px" not in css
    assert "min-width: 1200px" not in css
    # Phase 10 fix (found live at 390px wide): the top bar holds
    # ~20 buttons — without flex-wrap it ran off the side of the
    # screen in one long row and buttons past the edge could not be
    # tapped. It must wrap.
    topbar = re.search(r"\.topbar\s*\{([^}]*)\}", css)
    assert topbar is not None
    assert "flex-wrap: wrap" in topbar.group(1)


def test_mobile_ready_versioned_api(client):
    headers = _owner_headers(client)
    status = client.get("/api/v1/status", headers=headers)
    assert status.status_code == 200
    assert status.json()["api_version"] == "1"
    assert status.json()["app_version"]


def test_mobile_is_future_in_api_not_shipped(client):
    headers = _owner_headers(client)
    for pid in ("mobile-android", "mobile-ios"):
        detail = client.get(f"/api/v1/platforms/{pid}", headers=headers)
        assert detail.json()["status"] == "future"
        assert detail.json()["verified"] == "untested"


# ----------------------------------------------------------------------
# T-10 — security on the platform surface: read-only, no secrets
# ----------------------------------------------------------------------


def test_platform_surface_is_read_only():
    # No POST/PUT/DELETE platform route exists anywhere in main.py.
    text = (REPO / "backend" / "main.py").read_text()
    assert not re.search(
        r"@app\.(post|put|delete|patch)\(\"/api/v1/platforms", text
    )


def test_client_secrets_scan_is_clean():
    from scripts.scan_client_secrets import scan_files

    assert scan_files() == []
