"""Platform detection from the client environment (Phase 10, T-1).

Detects the platform from the User-Agent string, plus the Electron
environment when the client IS the Electron build (the preload
exposes ``window.electronPlatform`` — see ``deployment/electron/
preload.js`` — so the dashboard can report it honestly).

Honest limits, stated in the result instead of hidden:
- Windows NT 10.0 covers BOTH Windows 10 and Windows 11 — the
  user-agent cannot tell them apart. Detection returns the
  detection-only id ``windows-10-11`` with ``ambiguity`` listing both,
  and the guidance to check Settings → System → About. It never
  guesses one of the two.
- A macOS browser UA says nothing about whether the Electron build
  is installed — it is the web route, not the Electron route.
- An empty or unrecognised UA falls back to ``web-pwa`` (the generic
  web route) with ``confidence: "low"`` — the app still works there.
"""

from __future__ import annotations

# Detection-only id: NOT a matrix entry. NT 10.0 is shared by Win 10
# and Win 11, so neither can be named from the UA alone.
WINDOWS_10_11 = "windows-10-11"


def detect_platform(
    user_agent: str | None,
    *,
    electron_platform: str | None = None,
    electron_version: str | None = None,
) -> dict:
    """Detect the platform for a client.

    ``electron_platform`` is the Node ``process.platform`` value
    reported by the Electron build (``win32``/``darwin``/``linux``);
    when present, the client IS the Electron app, so the Electron
    route is certain. On ``win32`` the Electron build is the
    Windows 11 build — Windows 10 uses the light-web route, never
    Electron — so win32 maps to ``windows-11`` and says so.
    """
    ua = (user_agent or "").strip()

    if electron_platform:
        mapping = {
            "win32": "windows-11",
            "darwin": "macos",
            "linux": "linux",
        }
        platform_id = mapping.get(electron_platform)
        if platform_id is not None:
            return {
                "platform_id": platform_id,
                "route": "electron",
                "confidence": "high",
                "ambiguity": [],
                "electron": True,
                "electron_version": electron_version,
                "note": (
                    "Electron client (process.platform "
                    f"{electron_platform!r}); on win32 the Electron build "
                    "is the Windows 11 build — Windows 10 uses the "
                    "light-web route, never Electron."
                    if electron_platform == "win32"
                    else "Electron client."
                ),
            }
        return {
            "platform_id": "web-pwa",
            "route": "pwa",
            "confidence": "low",
            "ambiguity": [],
            "electron": True,
            "electron_version": electron_version,
            "note": f"Electron client on unrecognised platform {electron_platform!r}; falling back to the web route.",
        }

    low = ua.lower()
    if "electron/" in low:
        # The UA itself carries the Electron token; the OS token in
        # the same UA still cannot separate Win 10 from Win 11.
        if "windows nt 10.0" in low:
            return {
                "platform_id": WINDOWS_10_11,
                "route": "electron",
                "confidence": "medium",
                "ambiguity": ["windows-10", "windows-11"],
                "electron": True,
                "electron_version": None,
                "note": (
                    "Electron client on Windows NT 10.0 — the UA cannot "
                    "tell Windows 10 from Windows 11; check Settings → "
                    "System → About. The Electron build is the Windows "
                    "11 build; Windows 10 uses light web."
                ),
            }
        if "macintosh" in low or "mac os x" in low:
            return _electron("macos", ua)
        if "linux" in low:
            return _electron("linux", ua)
        return _electron("web-pwa", ua)

    if "cros" in low:
        return {
            "platform_id": "chromebook-pwa",
            "route": "pwa",
            "confidence": "high",
            "ambiguity": [],
            "electron": False,
            "electron_version": None,
            "note": "ChromeOS device — the Chromebook PWA is the primary route; no Electron is required.",
        }
    if "android" in low:
        return _mobile("mobile-android", ua)
    if "iphone" in low or "ipad" in low:
        return _mobile("mobile-ios", ua)
    if "windows nt 10.0" in low:
        return {
            "platform_id": WINDOWS_10_11,
            "route": "light-web-or-electron",
            "confidence": "medium",
            "ambiguity": ["windows-10", "windows-11"],
            "electron": False,
            "electron_version": None,
            "note": (
                "Windows NT 10.0 covers both Windows 10 and Windows 11 "
                "— the user-agent cannot tell them apart. Windows 11: "
                "use the Electron build. Windows 10: use the system-"
                "Chrome light web. Check Settings → System → About."
            ),
        }
    if "windows nt 6.3" in low or "windows nt 6.2" in low:
        return {
            "platform_id": "windows-8",
            "route": "light-web",
            "confidence": "high",
            "ambiguity": [],
            "electron": False,
            "electron_version": None,
            "note": "Windows 8/8.1 — light web version only, never a heavy Electron app.",
        }
    if "windows nt 6.1" in low:
        return {
            "platform_id": "windows-7",
            "route": "none",
            "confidence": "high",
            "ambiguity": [],
            "electron": False,
            "electron_version": None,
            "note": "Windows 7 — fully excluded by v3 §19. No build, no support.",
        }
    if "windows" in low:
        return {
            "platform_id": "web-pwa",
            "route": "pwa",
            "confidence": "low",
            "ambiguity": ["windows-10", "windows-11", "windows-8", "windows-7"],
            "electron": False,
            "electron_version": None,
            "note": "Windows, version not identifiable from the user-agent — falling back to the web route.",
        }
    if "macintosh" in low or "mac os x" in low:
        return {
            "platform_id": "macos",
            "route": "pwa",
            "confidence": "medium",
            "ambiguity": [],
            "electron": False,
            "electron_version": None,
            "note": "macOS browser — the web route. The Electron build is a separate download.",
        }
    if "linux" in low:
        return {
            "platform_id": "linux",
            "route": "pwa",
            "confidence": "medium",
            "ambiguity": [],
            "electron": False,
            "electron_version": None,
            "note": "Linux browser — the web route. The Electron AppImage is a separate download.",
        }
    return {
        "platform_id": "web-pwa",
        "route": "pwa",
        "confidence": "low",
        "ambiguity": [],
        "electron": False,
        "electron_version": None,
        "note": "User-agent not recognised — falling back to the generic web route, which works in any current browser.",
    }


def _electron(platform_id: str, ua: str) -> dict:
    return {
        "platform_id": platform_id,
        "route": "electron",
        "confidence": "high",
        "ambiguity": [],
        "electron": True,
        "electron_version": None,
        "note": "Electron client (Electron token in the user-agent).",
    }


def _mobile(platform_id: str, ua: str) -> dict:
    return {
        "platform_id": platform_id,
        "route": "future",
        "confidence": "high",
        "ambiguity": [],
        "electron": False,
        "electron_version": None,
        "note": (
            "Mobile device — no mobile app is shipped yet (future "
            "stage). The PWA in the mobile browser is the closest "
            "equivalent."
        ),
    }
