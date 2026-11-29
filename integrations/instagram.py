"""Instagram integration — official Instagram Graph API v19.0.

Publishing is the API's real two-step flow: create a media container
(``POST /me/media`` with an image URL + caption), then publish it
(``POST /me/media_publish`` with the container id). Both steps happen
inside the single confirm call, so the owner confirms once and the
app performs the documented sequence — nothing is published from a
draft alone.
"""

from __future__ import annotations

from .base import BaseIntegration, CredentialSpec, WorkflowSpec


class InstagramIntegration(BaseIntegration):
    name = "instagram"
    display_name = "Instagram"
    api_name = "Instagram Graph API v19.0"
    api_base = "https://graph.instagram.com/v19.0"
    docs_url = "https://developers.facebook.com/docs/instagram-platform/instagram-graph-api"
    required_credentials = [
        CredentialSpec(
            "INSTAGRAM_ACCESS_TOKEN",
            "Instagram access token (Business/Creator account, "
            "instagram_basic + instagram_content_publish)",
            where_to_get="Meta for Developers → your app → Instagram Graph API → access token for the connected Business/Creator account.",
        ),
    ]
    workflows = [
        WorkflowSpec(
            "profile_info", "read", "Profile info",
            "Read the account id and username the token belongs to.",
            requires_env=("INSTAGRAM_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "list_media", "read", "List recent media",
            "List the most recent media (caption, type, time).",
            requires_env=("INSTAGRAM_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "publish_photo", "mutating", "Publish a photo post",
            "Publish a photo from a publicly reachable image URL with a caption. "
            "Draft → confirm only; the two-step container + publish flow runs inside confirm.",
            requires_env=("INSTAGRAM_ACCESS_TOKEN",),
        ),
    ]

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._credential('INSTAGRAM_ACCESS_TOKEN')}"}

    def _probe(self) -> dict:
        data = self._get(
            f"{self.api_base}/me",
            headers=self._headers(),
            params={"fields": "id,username"},
        )
        return self._account_summary(data)

    def _read(self, action: str, params: dict) -> dict:
        if action == "profile_info":
            return self._probe()
        if action == "list_media":
            return self._get(
                f"{self.api_base}/me/media",
                headers=self._headers(),
                params={"fields": "id,caption,media_type,timestamp", "limit": "5"},
            )
        raise ValueError(f"Unknown read action {action!r}.")

    def validate_mutating_payload(self, action: str, payload: dict) -> None:
        super().validate_mutating_payload(action, payload)
        if action == "publish_photo":
            image_url = str(payload.get("image_url", "")).strip()
            caption = str(payload.get("caption", "")).strip()
            if not image_url.startswith("https://"):
                raise ValueError("Payload 'image_url' must be a publicly reachable https:// URL.")
            if len(caption) > 2200:
                raise ValueError("Payload 'caption' must be at most 2200 characters.")

    def _mutate(self, action: str, payload: dict) -> dict:
        if action == "publish_photo":
            container = self._post(
                f"{self.api_base}/me/media",
                headers=self._headers(),
                payload={
                    "image_url": str(payload["image_url"]).strip(),
                    "caption": str(payload.get("caption", "")).strip(),
                },
            )
            creation_id = container.get("id")
            if not creation_id:
                raise ValueError(
                    f"Instagram did not return a media container id: {str(container)[:300]}"
                )
            published = self._post(
                f"{self.api_base}/me/media_publish",
                headers=self._headers(),
                payload={"creation_id": creation_id},
            )
            return {"container_id": creation_id, "published": published}
        raise ValueError(f"Unknown mutating action {action!r}.")
