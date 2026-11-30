"""The Electron version record (Phase 10, amendments §E decision 7).

Amendment §E decision 7: "Electron — 35 NOT final. Stable, suitable
version to be chosen after all required OS, security, performance
and compatibility tests."

The evidence gathered in Phase 10 (this VM, 2026-11-30):
- Installed: Electron 35.7.5 (deployment/electron/node_modules/
  electron/package.json), electron-builder 26.
- Linux: the dir + AppImage targets build here, and the Linux build
  launches under Xvfb and passes the smoke suite (sign-in, dashboard,
  chat round-trip, one agent call). See documentation/platforms.md.
- Windows 11 (NSIS): the win-unpacked dir build succeeds on Linux,
  but the NSIS installer CANNOT be built here — electron-builder must
  run the 32-bit NSIS stub installer under Wine to extract the
  uninstaller, and no 32-bit Wine runs in this VM (system
  wine32:i386 is uninstallable; the bundled Wine 11.0 x86_64 toolset
  cannot run 32-bit PE). It has NEVER been launched on a real
  Windows 11 device — UNTESTED on device.
- macOS (dmg/zip, unsigned): the .zip DOES build on Linux (103.6 MB,
  full UNIQUE AI.app, contents verified); the .dmg CANNOT be built on
  Linux — electron-builder needs macOS-only `sips` (spawn sips
  ENOENT) and `hdiutil` — and a signed build needs macOS + an Apple
  Developer identity. No .dmg was produced here.
- Security: T-10 — the full security suite runs on the Linux build
  (same backend code as every platform); no secret lives in the
  Electron wrapper (scripts/scan_client_secrets.py is clean).

DECISION (Phase 10, evidence-based, not a blanket "final"):
Electron **35.7.5 is ADOPTED as the tested version for the Linux
build** — it is the version that actually launched and passed the
smoke suite here. It is NOT declared final for Windows/macOS: those
platforms need their own on-device launch + smoke evidence (Phase 11
on real hardware) before any version is called final for them. No
version is pinned that was never tested — 35.7.5 is the version that
was installed and tested, and the pin stays ``^35.0.0`` so a patch
update can be adopted only after re-running the same evidence.
"""

from __future__ import annotations

import json
import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def installed_electron_version(repo_root: str | None = None) -> str | None:
    """The installed Electron version, read from the real package.json.

    Returns None when Electron is not installed (no guessing).
    """
    root = repo_root or REPO
    path = os.path.join(
        root, "deployment", "electron", "node_modules", "electron", "package.json"
    )
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh).get("version")
    except (OSError, ValueError, AttributeError):
        return None


def installed_builder_version(repo_root: str | None = None) -> str | None:
    """The installed electron-builder version, read from package.json."""
    root = repo_root or REPO
    path = os.path.join(
        root, "deployment", "electron", "node_modules", "electron-builder", "package.json"
    )
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh).get("version")
    except (OSError, ValueError, AttributeError):
        return None


ELECTRON_RECORD = {
    "version": "35.7.5",
    "version_range": "^35.0.0",
    "builder": "electron-builder 26",
    "decision": (
        "ADOPTED as the tested version for the Linux build (launched "
        "under Xvfb, smoke suite green, Phase 10). NOT declared final "
        "for Windows/macOS — those need on-device launch + smoke "
        "evidence on real hardware (Phase 11) first."
    ),
    "decision_basis": "amendments §E decision 7 — stable version chosen only after compatibility/security/performance tests",
    "evidence": {
        "linux": "built + launched under Xvfb + smoke suite green (this VM, 2026-11-30)",
        "windows_11": "win-unpacked dir build succeeds on Linux; NSIS installer CANNOT be built here (needs 32-bit Wine — system wine32:i386 uninstallable, bundled Wine 11.0 x86_64 cannot run 32-bit PE); UNTESTED on a real Windows 11 device",
        "macos": ".zip builds on Linux (103.6 MB full .app, contents verified); .dmg CANNOT be built on Linux (needs macOS-only sips/hdiutil — spawn sips ENOENT); UNTESTED on a real Mac",
    },
    "security_note": (
        "Same backend code on every platform; full security suite "
        "green on the Linux build; no secret in the Electron wrapper."
    ),
}
