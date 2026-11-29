"""TikTok integration — official TikTok API v2 (Login Kit + Video).

Publishing is NOT offered as an executable workflow in this phase:
the Content Posting API is a multi-step upload flow (init → upload
the video bytes → publish) that needs a video file the owner
supplies, and building it half-way would be a fake "publish"
button. It is listed below as unavailable with the exact reason, and
the API refuses a draft for it with 400. Reading the account and
listing videos are real single REST calls and are offered.
"""

from __future__ import annotations

from .base import BaseIntegration, CredentialSpec, WorkflowSpec


class TikTokIntegration(BaseIntegration):
    name = "tiktok"
    display_name = "TikTok"
    api_name = "TikTok API v2"
    api_base = "https://open.tiktokapis.com/v2"
    docs_url = "https://developers.tiktok.com/doc/overview"
    required_credentials = [
        CredentialSpec(
            "TIKTOK_ACCESS_TOKEN",
            "TikTok access token (Login Kit, user.info.basic + video.list scopes)",
            where_to_get="TikTok for Developers → your app → Login Kit → OAuth authorization for the owner's account.",
        ),
    ]
    workflows = [
        WorkflowSpec(
            "profile_info", "read", "Profile info",
            "Read the account's open_id, display name and avatar.",
            requires_env=("TIKTOK_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "list_videos", "read", "List videos",
            "List the account's videos (title, creation time).",
            requires_env=("TIKTOK_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "publish_video", "mutating", "Publish a video",
            "Publish a video via the Content Posting API.",
            available=False,
            unavailable_reason=(
                "TikTok publishing needs the Content Posting API upload flow "
                "(init → upload video bytes → publish) with a video file supplied "
                "by the owner; that flow is not built in this phase. Drafts for "
                "it are refused — nothing here pretends to publish."
            ),
            requires_env=("TIKTOK_ACCESS_TOKEN",),
        ),
    ]

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._credential('TIKTOK_ACCESS_TOKEN')}"}

    def _probe(self) -> dict:
        data = self._get(
            f"{self.api_base}/user/info/",
            headers=self._headers(),
            params={"fields": "open_id,display_name,avatar_url"},
        )
        user = data.get("data", {}).get("user", {}) if isinstance(data, dict) else {}
        return self._account_summary(user, ("open_id", "display_name", "avatar_url"))

    def _read(self, action: str, params: dict) -> dict:
        if action == "profile_info":
            return self._probe()
        if action == "list_videos":
            return self._post(
                f"{self.api_base}/video/list/",
                headers=self._headers(),
                payload={"max_count": 10, "fields": ["id", "title", "create_time"]},
            )
        raise ValueError(f"Unknown read action {action!r}.")

    def _mutate(self, action: str, payload: dict) -> dict:
        raise ValueError(
            f"Mutating action {action!r} is not available for TikTok in this phase."
        )
