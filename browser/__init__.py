"""UNIQUE AI browser package (Master Plan 1, Phase 8, plan §5).

Seven independent live browser workspaces — one persistent Chromium
context per agent, with its own profile directory. See
``browser/manager.py`` (the workspaces) and ``browser/egress_relay.py``
(the loopback relay for authenticated egress proxies).
"""

from browser.egress_relay import EgressRelay, RelayError, resolve_upstream_proxy
from browser.manager import (
    WorkspaceError,
    WorkspaceManager,
    WorkspaceValidationError,
)

__all__ = [
    "EgressRelay",
    "RelayError",
    "WorkspaceError",
    "WorkspaceManager",
    "WorkspaceValidationError",
    "resolve_upstream_proxy",
]
