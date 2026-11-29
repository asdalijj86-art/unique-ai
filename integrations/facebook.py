"""Facebook integration — official Meta Graph API v19.0."""

from __future__ import annotations

from .base import BaseIntegration, CredentialSpec, WorkflowSpec


class FacebookIntegration(BaseIntegration):
    name = "facebook"
    display_name = "Facebook"
    api_name = "Meta Graph API v19.0"
    api_base = "https://graph.facebook.com/v19.0"
    docs_url = "https://developers.facebook.com/docs/graph-api"
    required_credentials = [
        CredentialSpec(
            "FACEBOOK_ACCESS_TOKEN",
            "Facebook access token (user token for a profile, or Page "
            "token for a Page — publishing needs pages_manage_posts)",
            where_to_get="Meta for Developers → your app → Graph API Explorer, or a long-lived Page token.",
        ),
    ]
    workflows = [
        WorkflowSpec(
            "profile_info", "read", "Profile / Page info",
            "Read the id and name the token belongs to.",
            requires_env=("FACEBOOK_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "list_posts", "read", "List recent posts",
            "List the most recent posts on the profile/Page feed (message + time).",
            requires_env=("FACEBOOK_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "publish_post", "mutating", "Publish a post",
            "Publish a text post to the profile/Page feed. Draft → confirm only.",
            requires_env=("FACEBOOK_ACCESS_TOKEN",),
        ),
    ]

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._credential('FACEBOOK_ACCESS_TOKEN')}"}

    def _probe(self) -> dict:
        data = self._get(
            f"{self.api_base}/me",
            headers=self._headers(),
            params={"fields": "id,name"},
        )
        return self._account_summary(data)

    def _read(self, action: str, params: dict) -> dict:
        if action == "profile_info":
            return self._probe()
        if action == "list_posts":
            return self._get(
                f"{self.api_base}/me/posts",
                headers=self._headers(),
                params={"fields": "id,message,created_time", "limit": "5"},
            )
        raise ValueError(f"Unknown read action {action!r}.")

    def validate_mutating_payload(self, action: str, payload: dict) -> None:
        super().validate_mutating_payload(action, payload)
        if action == "publish_post":
            message = str(payload.get("message", "")).strip()
            if not message:
                raise ValueError("Payload 'message' must not be empty.")
            if len(message) > 63206:
                raise ValueError("Payload 'message' is too long for a Facebook post.")

    def _mutate(self, action: str, payload: dict) -> dict:
        if action == "publish_post":
            return self._post(
                f"{self.api_base}/me/feed",
                headers=self._headers(),
                payload={"message": str(payload["message"]).strip()},
            )
        raise ValueError(f"Unknown mutating action {action!r}.")
