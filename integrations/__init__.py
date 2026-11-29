"""UNIQUE AI integrations (Master Plan 1, Phase 12, plan §11).

Eight modular integrations over the services' official REST APIs —
WhatsApp, Facebook, Instagram, TikTok, YouTube, Gmail, Google Drive,
Calendar — with honest statuses (``connected`` only after a live
probe succeeds) and a two-step draft → confirm flow for every
send / publish / delete / irreversible action.

Credentials come only from environment variables, read at call time.
No secret is hardcoded, stored in the repo, logged, or returned by
any API response. See ``documentation/integrations.md``.
"""

from integrations.base import (
    BaseIntegration,
    IntegrationError,
    NeedsCredentialsError,
    UnsupportedActionError,
)
from integrations.registry import INTEGRATION_NAMES, build_registry
from integrations.service import (
    Draft,
    DraftNotFound,
    DraftNotPending,
    IntegrationNotFound,
    IntegrationService,
)

__all__ = [
    "BaseIntegration",
    "Draft",
    "DraftNotFound",
    "DraftNotPending",
    "INTEGRATION_NAMES",
    "IntegrationError",
    "IntegrationNotFound",
    "IntegrationService",
    "NeedsCredentialsError",
    "UnsupportedActionError",
    "build_registry",
]
