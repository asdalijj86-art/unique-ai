"""Per-platform size measurements (Phase 10, T-26).

v3 §21 / T-26 require five numbers per platform:
    1. download package
    2. installed base app
    3. optional voice models
    4. full offline models
    5. storage used after updates

Each number carries a ``status``:
- ``measured`` — weighed on disk in this VM, with the path.
- ``documented`` — a size the code itself states (Whisper ``base``
  ~145 MB, voice/stt.py) but that was not downloaded here.
- ``untested`` — no measurement exists here; the reason is stated.
- ``not-applicable`` — the platform has no package of that kind
  (e.g. no download package for a light-web route).

The <1 GB base-install target (§21) is a TARGET, not a guarantee
(amendments §C V3-4, still awaiting the user's confirmation as a
hard gate). No feature is cut to hit it. The measured Linux
installed base (278.0 MB, re-measured Phase 11, 2026-12-01; 276.7 MB
at Phase 10) is under 1 GB; the FULL install
(repo + venv + Chromium + models + Electron app, ~2.3 GB per
deployment/README.md) is not the base app and is reported
separately so the two are never confused.
"""

from __future__ import annotations

import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_MB = 1024 * 1024


def _dir_bytes(path: str) -> int:
    total = 0
    for dirpath, _dirnames, filenames in os.walk(path):
        for name in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, name))
            except OSError:
                continue
    return total


def _mb(bytes_value: int) -> float:
    return round(bytes_value / _MB, 1)


def _measured(mb: float, note: str) -> dict:
    return {"mb": mb, "status": "measured", "note": note}


def _untested(note: str) -> dict:
    return {"mb": None, "status": "untested", "note": note}


def _na(note: str) -> dict:
    return {"mb": None, "status": "not-applicable", "note": note}


def _voice_models() -> dict:
    """Voice-model sizes, measured Phase 11 (2026-12-01) from the
    on-disk caches in this VM (``~/.cache/huggingface/hub`` with
    ``du -L``, ``~/.cache/unique-ai/piper-voices``):

    - Whisper ``base`` 142 MB (documented ~145 MB in voice/stt.py —
      confirmed by measurement), ``tiny`` 75 MB, ``small`` 464 MB,
      ``medium`` 1.6 GB.
    - Piper Urdu voices on disk: ur_PK-aegis_female-medium 63.5 MB +
      ur_PK-fasih-medium 64.8 MB = ~123 MB for the two voices
      (~65 MB each, as voice/piper_tts.py states).

    The caches live outside the repo, so these are host-cache
    measurements, not repo bytes. There is no single defined "full
    offline pack" to total — the parts above are the measurement;
    ``full_offline_models`` stays untested for that reason.
    """
    return {
        "optional_voice_models": {
            "mb": 142.0,
            "status": "measured",
            "note": (
                "Whisper 'base' 142 MB measured on disk "
                "(~/.cache/huggingface/hub, du -L, Phase 11 2026-12-01; "
                "documented ~145 MB in voice/stt.py). Also measured: "
                "tiny 75 MB, small 464 MB, medium 1.6 GB. Piper Urdu "
                "voices on disk: 123 MB for two voices "
                "(aegis 63.5 MB + fasih 64.8 MB)."
            ),
        },
        "full_offline_models": _untested(
            "No single 'full offline pack' is defined in the plan, so "
            "no one total is claimed; the parts are measured (see "
            "optional_voice_models: Whisper base 142 / small 464 / "
            "tiny 75 MB, Piper Urdu 123 MB for two voices)."
        ),
        "post_update_storage": _untested(
            "No update cycle has been run on any platform build here, "
            "so post-update storage cannot be measured yet."
        ),
    }


def measure_sizes(repo_root: str | None = None) -> dict:
    """Measure the five T-26 numbers per platform, where measurable.

    Returns ``{platform_id: {download_package, installed_base,
    optional_voice_models, full_offline_models,
    post_update_storage}}``. Every entry says whether it was
    measured, documented, untested or not applicable — and why.
    """
    root = repo_root or REPO
    frontend_bytes = _dir_bytes(os.path.join(root, "frontend"))
    linux_unpacked = os.path.join(
        root, "deployment", "electron", "dist", "linux-unpacked"
    )
    linux_bytes = _dir_bytes(linux_unpacked) if os.path.isdir(linux_unpacked) else 0
    dist_dir = os.path.join(root, "deployment", "electron", "dist")

    def _dist_file_bytes(suffixes: tuple[str, ...]) -> int:
        if not os.path.isdir(dist_dir):
            return 0
        total = 0
        for name in os.listdir(dist_dir):
            if name.lower().endswith(suffixes):
                try:
                    size = os.path.getsize(os.path.join(dist_dir, name))
                except OSError:
                    continue
                # Guard: a failed NSIS run leaves a 161 KB stub
                # "UNIQUE AI Setup 1.0.0.exe" (the uninstaller-builder
                # stub, compiled before the wine step fails) — that is
                # NOT an installer. Only a file big enough to embed
                # the ~90 MB payload counts as a measured installer.
                if name.lower().endswith(".exe") and size < 10 * _MB:
                    continue
                total += size
        return total

    win_bytes = _dist_file_bytes((".exe",))
    mac_bytes = _dist_file_bytes((".dmg", ".zip"))
    voice = _voice_models()

    def _with_voice(download: dict, installed: dict) -> dict:
        return {
            "download_package": download,
            "installed_base": installed,
            "optional_voice_models": voice["optional_voice_models"],
            "full_offline_models": voice["full_offline_models"],
            "post_update_storage": voice["post_update_storage"],
        }

    sizes: dict[str, dict] = {}

    # PWA routes: the "download package" is the app shell itself.
    pwa_download = _measured(
        _mb(frontend_bytes),
        "frontend/ directory (app shell: HTML/CSS/JS, manifest, service worker, icons, vendored MapLibre) weighed on disk.",
    )
    pwa_installed = _measured(
        _mb(frontend_bytes),
        "Installed PWA = the cached app shell (service-worker cache); same bytes as the download, no Electron runtime.",
    )
    for pid in ("chromebook-pwa", "web-pwa"):
        sizes[pid] = _with_voice(pwa_download, pwa_installed)

    # Linux Electron: measured from the real packaged build.
    if linux_bytes:
        sizes["linux"] = _with_voice(
            _measured(
                _mb(linux_bytes),
                "deployment/electron/dist/linux-unpacked weighed on disk (Electron ~180 MB + app source). AppImage, when built, is the same payload in one file.",
            ),
            _measured(
                _mb(linux_bytes),
                "deployment/electron/dist/linux-unpacked weighed on disk.",
            ),
        )
    else:
        sizes["linux"] = _with_voice(
            _untested("No Linux build exists in deployment/electron/dist/."),
            _untested("No Linux build exists in deployment/electron/dist/."),
        )

    # Windows 11 Electron: measured only if an installer exists.
    if win_bytes:
        sizes["windows-11"] = _with_voice(
            _measured(_mb(win_bytes), "Windows installer file(s) in deployment/electron/dist/ weighed on disk."),
            _untested("Installed size on Windows cannot be measured on Linux — needs a real Windows 11 install."),
        )
    else:
        sizes["windows-11"] = _with_voice(
            _untested("No Windows installer exists in deployment/electron/dist/ — the NSIS build result is recorded in documentation/platforms.md."),
            _untested("Installed size on Windows cannot be measured on Linux — needs a real Windows 11 install."),
        )

    # macOS Electron: the .zip builds on Linux; the .dmg does not.
    if mac_bytes:
        sizes["macos"] = _with_voice(
            _measured(_mb(mac_bytes), "macOS .zip in deployment/electron/dist/ weighed on disk (full UNIQUE AI.app). The .dmg CANNOT be built on Linux (needs macOS-only sips/hdiutil) — no .dmg exists."),
            _untested("Installed size on macOS cannot be measured on Linux — needs a real Mac install."),
        )
    else:
        sizes["macos"] = _with_voice(
            _untested("No macOS .zip exists in deployment/electron/dist/ — the .dmg cannot be built on Linux (needs macOS-only sips/hdiutil); see documentation/platforms.md."),
            _untested("Installed size on macOS cannot be measured on Linux — needs a real Mac install."),
        )

    # Light-web routes: no package, no install — the browser IS the app.
    for pid in ("windows-10", "windows-8"):
        sizes[pid] = _with_voice(
            _na("Light-web route: no download package — the PWA is served over HTTP in the system Chrome."),
            _na("Light-web route: no installed app — the browser cache holds the app shell (same bytes as the PWA shell)."),
        )

    # Mobile future: nothing shipped.
    for pid in ("mobile-android", "mobile-ios"):
        sizes[pid] = {
            "download_package": _na("Future stage — no mobile app is shipped."),
            "installed_base": _na("Future stage — no mobile app is shipped."),
            "optional_voice_models": voice["optional_voice_models"],
            "full_offline_models": voice["full_offline_models"],
            "post_update_storage": voice["post_update_storage"],
        }

    # Windows 7: excluded — every number is not applicable.
    sizes["windows-7"] = {
        key: _na("Windows 7 is fully excluded by v3 §19 — no package, no install.")
        for key in (
            "download_package",
            "installed_base",
            "optional_voice_models",
            "full_offline_models",
            "post_update_storage",
        )
    }

    return sizes
