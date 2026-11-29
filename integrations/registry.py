"""The eight Phase 12 integrations (Master Plan 1, plan §11)."""

from __future__ import annotations

from .base import BaseIntegration
from .calendar import CalendarIntegration
from .drive import DriveIntegration
from .facebook import FacebookIntegration
from .gmail import GmailIntegration
from .instagram import InstagramIntegration
from .tiktok import TikTokIntegration
from .whatsapp import WhatsAppIntegration
from .youtube import YouTubeIntegration

INTEGRATION_NAMES = (
    "whatsapp",
    "facebook",
    "instagram",
    "tiktok",
    "youtube",
    "gmail",
    "drive",
    "calendar",
)


def build_registry() -> dict[str, BaseIntegration]:
    """One instance per service, in plan §11 order."""
    instances: list[BaseIntegration] = [
        WhatsAppIntegration(),
        FacebookIntegration(),
        InstagramIntegration(),
        TikTokIntegration(),
        YouTubeIntegration(),
        GmailIntegration(),
        DriveIntegration(),
        CalendarIntegration(),
    ]
    registry = {instance.name: instance for instance in instances}
    assert tuple(registry) == INTEGRATION_NAMES, tuple(registry)
    return registry
