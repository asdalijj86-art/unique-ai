"""Platform compatibility (Master Plan 2 v3, Phase 10 — §19 + §26 phase 10).

The corrected §19 platform order governs (amendments §A — the user's
ruling, Chromebook FIRST; v3 §19's Web-first order is REJECTED):

    1. Chromebook PWA
    2. Web + PWA
    3. Windows 11 (Electron)
    4. macOS + Linux (Electron)
    5. Windows 10 (system-Chrome light web)
    6. Windows 8/8.1 (light web)
    7. Mobile Android/iOS (future stage)

Windows 7 is fully EXCLUDED. Chromebook PWA is the primary route;
Crostini Electron is NOT mandatory on the Chromebook. Windows 8/8.1
is a light web version, not a heavy Electron app. Mobile is
API/UI/data mobile-ready from the start — future stage, NOT shipped.

Nothing here claims a platform build works without actually building
it: a platform whose package was never built or never launched on
real hardware is marked UNTESTED (T-1's own method), never passed.
"""

from __future__ import annotations

from platforms.detection import detect_platform
from platforms.electron import ELECTRON_RECORD, installed_electron_version
from platforms.matrix import PLATFORMS, get_platform, platform_order
from platforms.sizes import measure_sizes

__all__ = [
    "PLATFORMS",
    "ELECTRON_RECORD",
    "detect_platform",
    "get_platform",
    "installed_electron_version",
    "measure_sizes",
    "platform_order",
]
