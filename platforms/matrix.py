"""The platform capability matrix (Master Plan 2 v3, Phase 10 — §19).

One entry per platform in the CORRECTED §19 order (amendments §A):
Chromebook PWA first, then Web + PWA, Windows 11, macOS + Linux,
Windows 10, Windows 8/8.1 light web, mobile future. Windows 7 is
EXCLUDED — it appears here only so the API can answer "excluded"
instead of "unknown".

``status`` values:
- ``supported`` — the route is built and verified where stated.
- ``light-web`` — no Electron build; the PWA served over plain HTTP
  in a stock Chrome profile IS the route.
- ``future`` — architecture kept mobile-ready from the start; the
  mobile app itself is NOT shipped.
- ``excluded`` — Windows 7, fully excluded by §19.

``verified`` is the honest test state for THIS install, per T-1:
a platform is only ``verified`` where it was actually built and
launched here; anything else is ``untested-on-device`` or
``untested`` and says so in ``verification_note``.
"""

from __future__ import annotations

# The corrected §19 order — the single source of truth for ordering.
# (v3 §19 as written put Web first; the user's ruling rejects that.)
PLATFORM_ORDER = [
    "chromebook-pwa",
    "web-pwa",
    "windows-11",
    "macos",
    "linux",
    "windows-10",
    "windows-8",
    "mobile-android",
    "mobile-ios",
    "windows-7",
]

PLATFORMS: list[dict] = [
    {
        "id": "chromebook-pwa",
        "order": 1,
        "name": "Chromebook (PWA)",
        "status": "supported",
        "route": "pwa",
        "electron_required": False,
        "primary": True,
        "browser_floor": "Chrome 80+ (service-worker support; ChromeOS ships a current Chrome)",
        "summary": (
            "Primary route — the user's Chromebook laptop is the base of "
            "the whole project. Install the PWA from Chrome; no Electron "
            "is required on the Chromebook and Crostini Electron is not "
            "a mandatory part."
        ),
        "install_steps": [
            "Start the backend (documentation/installation.md §3–§4) and open http://127.0.0.1:8000 in Chrome.",
            "Chrome menu → “Install UNIQUE AI” (or the install icon in the address bar).",
            "The app opens standalone with the navy theme colour and its own window.",
            "First load caches the app shell; afterwards the dashboard opens offline and the top bar says Offline.",
        ],
        "verified": "verified-here",
        "verification_note": (
            "Verified in this VM with headless Chromium (Playwright): "
            "manifest valid, service worker registers, app shell cached, "
            "dashboard loads offline from cache. Install on the user's "
            "real Chromebook is his eyes-on test (T-37)."
        ),
    },
    {
        "id": "web-pwa",
        "order": 2,
        "name": "Web + PWA (any desktop browser)",
        "status": "supported",
        "route": "pwa",
        "electron_required": False,
        "primary": False,
        "browser_floor": "Any current browser with service-worker support (Chrome/Edge/Firefox 80+, Safari 16.4+ for the worker)",
        "summary": (
            "The same PWA served over plain HTTP in any desktop browser. "
            "No install needed to use it; installing it makes it a "
            "standalone app."
        ),
        "install_steps": [
            "Start the backend and open the app URL in the browser.",
            "Use it as a web app, or install it from the browser menu for a standalone window.",
        ],
        "verified": "verified-here",
        "verification_note": (
            "Verified in this VM with headless Chromium (Playwright): "
            "dashboard loads, sign-in, chat round-trip and one agent "
            "call work over plain HTTP without Electron and without "
            "installing the PWA."
        ),
    },
    {
        "id": "windows-11",
        "order": 3,
        "name": "Windows 11 (Electron)",
        "status": "supported",
        "route": "electron",
        "electron_required": True,
        "primary": False,
        "browser_floor": "Not applicable — Electron bundles its own Chromium (35.7.5).",
        "summary": (
            "Full desktop app: Electron 35.7.5 window around the "
            "Python/FastAPI backend, packaged as an NSIS installer."
        ),
        "install_steps": [
            "Download the UNIQUE AI Windows installer (.exe, NSIS).",
            "Run it; it installs the app and a Start-menu shortcut.",
            "First launch starts the bundled backend on 127.0.0.1 and opens the dashboard.",
            "Python must be installed first (the package does not bundle Python) — see documentation/installation.md.",
        ],
        "verified": "untested-on-device",
        "verification_note": (
            "UNTESTED on a real Windows 11 device — no Windows hardware "
            "exists in this VM. The win-unpacked dir build succeeds on "
            "Linux (a real Windows .exe + resources, shippable as a "
            "zip), but the NSIS installer CANNOT be built here: "
            "electron-builder must run the 32-bit NSIS stub installer "
            "under Wine to extract the uninstaller, and no 32-bit Wine "
            "runs in this VM (system wine32:i386 is uninstallable — "
            "libpam-runtime:i386 has no candidate in Ubuntu noble — "
            "and the bundled Wine 11.0 x86_64 toolset cannot run "
            "32-bit PE). Build the installer on Windows, or on a Linux "
            "machine with working 32-bit Wine. See "
            "documentation/platforms.md for the exact errors."
        ),
    },
    {
        "id": "macos",
        "order": 4,
        "name": "macOS (Electron)",
        "status": "supported",
        "route": "electron",
        "electron_required": True,
        "primary": False,
        "browser_floor": "Not applicable — Electron bundles its own Chromium (35.7.5).",
        "summary": (
            "Full desktop app: Electron 35.7.5 window around the "
            "Python/FastAPI backend, packaged as an unsigned .dmg/.zip."
        ),
        "install_steps": [
            "Download the UNIQUE AI .dmg, open it and drag UNIQUE AI to Applications.",
            "First launch: right-click → Open (the build is unsigned, so Gatekeeper asks once).",
            "Python must be installed first (the package does not bundle Python) — see documentation/installation.md.",
        ],
        "verified": "untested-on-device",
        "verification_note": (
            "UNTESTED on a real Mac — no macOS hardware exists in this "
            "VM, and the build is unsigned (a signed/notarised .dmg "
            "needs macOS + an Apple Developer identity). The .zip "
            "target DOES build on Linux (103.6 MB, full UNIQUE AI.app, "
            "verified by listing its contents); the .dmg CANNOT be "
            "built on Linux — electron-builder needs macOS-only "
            "`sips` (spawn sips ENOENT) and `hdiutil`. See "
            "documentation/platforms.md."
        ),
    },
    {
        "id": "linux",
        "order": 4,
        "name": "Linux (Electron)",
        "status": "supported",
        "route": "electron",
        "electron_required": True,
        "primary": False,
        "browser_floor": "Not applicable — Electron bundles its own Chromium (35.7.5).",
        "summary": (
            "Full desktop app: Electron 35.7.5 window around the "
            "Python/FastAPI backend, packaged as an AppImage and as an "
            "unpacked directory."
        ),
        "install_steps": [
            "Download the AppImage, make it executable (chmod +x) and run it; or unpack the .tar.gz/dir build.",
            "First launch starts the bundled backend on 127.0.0.1 and opens the dashboard.",
            "Python must be installed first (the package does not bundle Python) — see documentation/installation.md.",
        ],
        "verified": "verified-here",
        "verification_note": (
            "Verified in this VM: the Linux dir build launches under "
            "Xvfb, the backend answers /health, the window loads the "
            "dashboard, and the smoke suite (sign-in, dashboard, chat "
            "round-trip, one agent call) is green."
        ),
    },
    {
        "id": "windows-10",
        "order": 5,
        "name": "Windows 10 (system-Chrome light web)",
        "status": "light-web",
        "route": "light-web",
        "electron_required": False,
        "primary": False,
        "browser_floor": "System Chrome 80+ (service-worker support). No Electron build is made for Windows 10.",
        "summary": (
            "Light web workspace in the system Chrome — the preferred "
            "Windows 10 route per §19. No heavy Electron app."
        ),
        "install_steps": [
            "Start the backend and open the app URL in the system Chrome.",
            "Use it as a web app, or install the PWA from Chrome for a standalone window.",
            "No Electron download and no installer are needed on Windows 10.",
        ],
        "verified": "verified-here-representative",
        "verification_note": (
            "Verified in a representative environment in this VM "
            "(headless Chromium, same engine as system Chrome): the "
            "app loads and core flows work over plain HTTP without "
            "Electron and without PWA install. A real Windows 10 "
            "device check is still UNTESTED — no Windows hardware "
            "here."
        ),
    },
    {
        "id": "windows-8",
        "order": 6,
        "name": "Windows 8 / 8.1 (light web)",
        "status": "light-web",
        "route": "light-web",
        "electron_required": False,
        "primary": False,
        "browser_floor": "A current Chrome (80+) with service-worker support. The Chrome version that shipped with Windows 8 does NOT support service workers — update Chrome first.",
        "summary": (
            "Light web version only — never a heavy Electron app. "
            "Needs a current Chrome; the stock old browser cannot run "
            "the offline shell."
        ),
        "install_steps": [
            "Update Chrome to a current version (80+).",
            "Start the backend and open the app URL in Chrome.",
            "Use it as a web app; the offline shell works once the service worker registers.",
        ],
        "verified": "verified-here-representative",
        "verification_note": (
            "Verified in a representative environment in this VM "
            "(headless Chromium): the light-web path works without "
            "Electron. A real Windows 8/8.1 device check is still "
            "UNTESTED — no Windows hardware here — and the old stock "
            "browser on those systems cannot run the service worker."
        ),
    },
    {
        "id": "mobile-android",
        "order": 7,
        "name": "Android (future)",
        "status": "future",
        "route": "future",
        "electron_required": False,
        "primary": False,
        "browser_floor": "Future stage — no app shipped. The versioned /api/v1 API, responsive layout and per-user data model are kept mobile-ready from the start.",
        "summary": (
            "Future stage, NOT shipped. The API, UI and data "
            "architecture are kept mobile-ready from the start so a "
            "mobile app can be built on the same backend later."
        ),
        "install_steps": [
            "No mobile app exists yet — use the PWA in the mobile browser as the closest equivalent.",
        ],
        "verified": "untested",
        "verification_note": (
            "Future stage: mobile-ready architecture verified "
            "(responsive layout, versioned API, no mobile blockers), "
            "but no mobile app is built or installed anywhere."
        ),
    },
    {
        "id": "mobile-ios",
        "order": 7,
        "name": "iOS (future)",
        "status": "future",
        "route": "future",
        "electron_required": False,
        "primary": False,
        "browser_floor": "Future stage — no app shipped. The versioned /api/v1 API, responsive layout and per-user data model are kept mobile-ready from the start.",
        "summary": (
            "Future stage, NOT shipped. Same mobile-ready backend and "
            "responsive UI as Android; no iOS app exists yet."
        ),
        "install_steps": [
            "No mobile app exists yet — use the PWA in the mobile browser as the closest equivalent.",
        ],
        "verified": "untested",
        "verification_note": (
            "Future stage: mobile-ready architecture verified "
            "(responsive layout, versioned API, no mobile blockers), "
            "but no mobile app is built or installed anywhere."
        ),
    },
    {
        "id": "windows-7",
        "order": 99,
        "name": "Windows 7 (excluded)",
        "status": "excluded",
        "route": "none",
        "electron_required": False,
        "primary": False,
        "browser_floor": "None — Windows 7 is fully excluded by v3 §19.",
        "summary": "Windows 7 is fully excluded. No build, no support, no light-web route.",
        "install_steps": [],
        "verified": "excluded",
        "verification_note": (
            "Excluded by v3 §19 (amendments §A confirms: Windows 7 "
            "remains fully excluded). Nothing is built or tested for it."
        ),
    },
]

_BY_ID = {entry["id"]: entry for entry in PLATFORMS}


def platform_order() -> list[str]:
    """Platform ids in the corrected §19 order (excluded last)."""
    return list(PLATFORM_ORDER)


def get_platform(platform_id: str) -> dict | None:
    """One matrix entry by id, or None for an unknown id."""
    return _BY_ID.get(platform_id)
