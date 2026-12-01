"""Named homes + per-drawer offline marking tests (Master Plan 2 v3, Phase 13).

Re-audit List 2 item 58: Task Manager / Memory Manager / Automation
Center had NO named home in §25's dashboard list. Phase 13 adds the
three named drawers (``frontend/app.js``) backed by EXISTING APIs
(background-jobs for Task Manager / Automation Center, memory for
Memory Manager).

Re-audit List 2 item 41: per-feature offline marking across drawers
was not separately evidenced — only the offline pill + the
OFFLINE_UNAVAILABLE list existed. Phase 13 adds a per-drawer marker
(``DRAWER_OFFLINE`` table + ``markDrawerOffline`` + nav marking via
``applyOfflineMarksToNav``).

These are static tests on the served frontend (same pattern as
tests/test_dashboard.py): the drawers are built by app.js at runtime,
so the served JS is the evidence that the ids, nav entries, API calls
and markers exist. A live-browser click-through is still outstanding
(no browser in this VM) and is NOT claimed here.
"""

from __future__ import annotations

import re

# Every drawer opened through openNamedDrawer in app.js must have an
# entry in the DRAWER_OFFLINE table — the test below enforces this by
# extracting the ids from the served JS instead of hard-coding them.
DRAWER_IDS = (
    "profile", "notifications", "cloud", "sync", "sessions", "account",
    "privacy", "camera", "platforms", "voice-settings", "alarms",
    "assistants", "agents", "controller", "settings", "security",
    "integrations", "workspace", "studios", "study", "side-browser",
    "task-manager", "memory-manager", "automation-center",
)


def _served_js(client):
    js = client.get("/app.js")
    assert js.status_code == 200
    assert "javascript" in js.headers["content-type"]
    return js.text


def test_three_named_homes_present(client):
    js = _served_js(client)
    # Drawer openers + titles.
    for fn, title in (
        ("openTaskManager", "Task Manager"),
        ("openMemoryManager", "Memory Manager"),
        ("openAutomationCenter", "Automation Center"),
    ):
        assert fn in js, f"{fn} missing from served app.js"
        assert title in js, f"drawer title {title!r} missing from served app.js"
    # Stable drawer ids (openNamedDrawer first argument).
    for drawer_id in ("task-manager", "memory-manager", "automation-center"):
        assert f'openNamedDrawer("{drawer_id}"' in js, f"drawer id {drawer_id!r} missing"


def test_three_named_nav_entries_present(client):
    js = _served_js(client)
    for btn_id in ("taskManagerBtn", "memoryManagerBtn", "automationCenterBtn"):
        assert btn_id in js, f"nav button {btn_id} missing from served app.js"
        assert f'"{btn_id}"' in js
    # The nav buttons are created in JS (topbar markup untouched) and
    # wired to their drawers.
    assert "addTopbarNavButton" in js
    assert "openTaskManager" in js and "openMemoryManager" in js and "openAutomationCenter" in js
    # Nav marking map covers all three.
    for drawer_id in ("task-manager", "memory-manager", "automation-center"):
        assert drawer_id in js


def test_named_homes_use_existing_apis_only(client):
    js = _served_js(client)
    # Task Manager + Automation Center read/run background jobs.
    assert "/api/v1/background-jobs" in js
    assert "/api/v1/background-jobs/run-due" in js
    # Memory Manager reads/searches/deletes/exports memory.
    assert "/api/memory/search?q=" in js
    assert "/api/memory/export" in js
    # No invented endpoint: the three drawers only call routes that
    # exist in backend/main.py (background-jobs, memory).
    assert "/api/v1/task-manager" not in js
    assert "/api/v1/memory-manager" not in js
    assert "/api/v1/automation-center" not in js


def test_every_drawer_has_offline_marker(client):
    js = _served_js(client)
    assert "DRAWER_OFFLINE" in js
    assert "markDrawerOffline" in js
    assert "applyOfflineMarksToNav" in js
    assert "openNamedDrawer" in js
    # The marker itself: a data attribute on the drawer element + a
    # visible badge line in the drawer body.
    assert "dataset.offlineAvailable" in js
    assert "drawerOfflineBadge" in js
    assert "data-drawer" in js or "dataset.drawer" in js
    # Every drawer id known to the app has a table entry with an
    # explicit offline value (yes / partial / no).
    for drawer_id in DRAWER_IDS:
        assert f'"{drawer_id}": {{ offline: "' in js, (
            f"drawer {drawer_id!r} has no DRAWER_OFFLINE entry"
        )
    # And every openNamedDrawer call site uses an id that is in the
    # table — no drawer opens unmarked.
    called = set(re.findall(r'openNamedDrawer\("([^"]+)"', js))
    assert called, "no openNamedDrawer call sites found"
    for drawer_id in sorted(called):
        assert drawer_id in DRAWER_IDS, f"drawer {drawer_id!r} opens without an offline entry"


def test_offline_badge_styles_present(client):
    css = client.get("/styles.css")
    assert css.status_code == 200
    for cls in (
        "drawer-offline-badge",
        "drawer-offline-yes",
        "drawer-offline-partial",
        "drawer-offline-no",
        "nav-offline-unavailable",
    ):
        assert cls in css.text, f"{cls} missing from served styles.css"
