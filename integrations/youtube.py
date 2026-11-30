"""YouTube integration — official YouTube Data API v3.

Two credential tiers, kept separate on purpose:

* ``YOUTUBE_API_KEY`` — read/search only (public data). The probe
  with a key fetches one well-known public video, which proves the
  key is valid without touching any account.
* ``YOUTUBE_ACCESS_TOKEN`` — OAuth 2.0 access token for the owner's
  channel (``youtube`` scope). Unlocks channel info and the mutating
  workflows below.

Video publishing is NOT offered as an executable workflow in this
phase: uploading needs the resumable-upload flow with the video bytes,
and building it half-way would be a fake "publish" button. It is
listed as unavailable with the exact reason. The mutating workflows
that ARE offered are real single REST calls: creating a playlist and
updating a video's title.
"""

from __future__ import annotations

from datetime import datetime, timezone

from .base import BaseIntegration, CredentialSpec, WorkflowSpec, resolve_env_value


class YouTubeIntegration(BaseIntegration):
    name = "youtube"
    display_name = "YouTube"
    api_name = "YouTube Data API v3"
    api_base = "https://www.googleapis.com/youtube/v3"
    docs_url = "https://developers.google.com/youtube/v3"
    required_credentials = [
        CredentialSpec(
            "YOUTUBE_API_KEY",
            "YouTube Data API key (read/search only — no account access)",
            required=False,
            where_to_get="Google Cloud Console → APIs & Services → Credentials → API key (YouTube Data API v3 enabled).",
        ),
        CredentialSpec(
            "YOUTUBE_ACCESS_TOKEN",
            "YouTube OAuth 2.0 access token for the owner's channel "
            "(youtube scope — channel info, playlists, video edits)",
            required=False,
            where_to_get="Google Cloud Console → OAuth 2.0 client → authorize the owner's Google account for the youtube scope.",
        ),
    ]
    workflows = [
        WorkflowSpec(
            "search", "read", "Search videos",
            "Search public YouTube videos by keyword.",
            requires_env=("YOUTUBE_API_KEY",),
        ),
        WorkflowSpec(
            "channel_info", "read", "My channel info",
            "Read the owner's channel title and description (OAuth).",
            requires_env=("YOUTUBE_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "create_playlist", "mutating", "Create a playlist",
            "Create a playlist on the owner's channel. Draft → confirm only.",
            requires_env=("YOUTUBE_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "update_video_title", "mutating", "Update a video title",
            "Change the title of one of the owner's videos. Draft → confirm only.",
            requires_env=("YOUTUBE_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "publish_video", "mutating", "Publish a video",
            "Upload + publish a video on the owner's channel.",
            available=False,
            unavailable_reason=(
                "Publishing needs the resumable-upload flow with the video bytes "
                "supplied by the owner; that flow is not built in this phase. "
                "Drafts for it are refused — nothing here pretends to publish."
            ),
            requires_env=("YOUTUBE_ACCESS_TOKEN",),
        ),
    ]

    # YouTube is the one integration where "required" is per-workflow,
    # not global: either credential tier alone is enough to connect.
    def missing_credentials(self) -> list[str]:
        if not (resolve_env_value("YOUTUBE_API_KEY") or resolve_env_value("YOUTUBE_ACCESS_TOKEN")):
            return ["YOUTUBE_API_KEY", "YOUTUBE_ACCESS_TOKEN"]
        return []

    def missing_for_workflow(self, workflow: WorkflowSpec) -> list[str]:
        # Search works with EITHER credential tier (API key for public
        # data, or the OAuth token) — the only workflow with an OR.
        if workflow.action == "search":
            if resolve_env_value("YOUTUBE_API_KEY") or resolve_env_value("YOUTUBE_ACCESS_TOKEN"):
                return []
            return ["YOUTUBE_API_KEY or YOUTUBE_ACCESS_TOKEN"]
        return super().missing_for_workflow(workflow)
        key = resolve_env_value("YOUTUBE_API_KEY")
        return {"key": key} if key else {}

    def _oauth_headers(self) -> dict:
        return {"Authorization": f"Bearer {self._credential('YOUTUBE_ACCESS_TOKEN')}"}

    def _probe(self) -> dict:
        token = resolve_env_value("YOUTUBE_ACCESS_TOKEN")
        if token:
            data = self._get(
                f"{self.api_base}/channels",
                headers=self._oauth_headers(),
                params={"part": "snippet", "mine": "true"},
            )
            items = data.get("items", [])
            if items:
                snippet = items[0].get("snippet", {})
                return {"id": items[0].get("id"), "title": snippet.get("title")}
            return {}
        # API-key probe: one well-known public video — proves the key
        # without touching any account.
        data = self._get(
            f"{self.api_base}/videos",
            params={**self._api_key_params(), "part": "snippet", "id": "dQw4w9WgXcQ"},
        )
        items = data.get("items", [])
        if items:
            return {"api_key_valid": True, "probe_video": items[0].get("snippet", {}).get("title", "")}
        return {"api_key_valid": False}

    def _read(self, action: str, params: dict) -> dict:
        if action == "search":
            query = str(params.get("q", "") or params.get("query", "")).strip()
            if not query:
                raise ValueError("Search needs a 'q' parameter.")
            return self._get(
                f"{self.api_base}/search",
                headers=self._oauth_headers() if resolve_env_value("YOUTUBE_ACCESS_TOKEN") else None,
                params={
                    **self._api_key_params(),
                    "part": "snippet",
                    "q": query,
                    "type": "video",
                    "maxResults": "5",
                },
            )
        if action == "channel_info":
            return self._probe()
        raise ValueError(f"Unknown read action {action!r}.")

    def validate_mutating_payload(self, action: str, payload: dict) -> None:
        super().validate_mutating_payload(action, payload)
        if action == "create_playlist":
            if not str(payload.get("title", "")).strip():
                raise ValueError("Payload 'title' must not be empty.")
            privacy = str(payload.get("privacy", "private")).strip().lower()
            if privacy not in ("private", "unlisted", "public"):
                raise ValueError("Payload 'privacy' must be 'private', 'unlisted' or 'public'.")
        if action == "update_video_title":
            if not str(payload.get("video_id", "")).strip():
                raise ValueError("Payload 'video_id' must not be empty.")
            if not str(payload.get("title", "")).strip():
                raise ValueError("Payload 'title' must not be empty.")

    def _mutate(self, action: str, payload: dict) -> dict:
        if action == "create_playlist":
            return self._post(
                f"{self.api_base}/playlists",
                headers=self._oauth_headers(),
                params={"part": "snippet,status"},
                payload={
                    "snippet": {
                        "title": str(payload["title"]).strip(),
                        "description": str(payload.get("description", "")).strip(),
                    },
                    "status": {
                        "privacyStatus": str(payload.get("privacy", "private")).strip().lower()
                    },
                },
            )
        if action == "update_video_title":
            return self._put_video_title(payload)
        raise ValueError(f"Unknown mutating action {action!r}.")

    def _put_video_title(self, payload: dict) -> dict:
        # The videos.update call needs the full snippet; fetch the
        # current one first so nothing else about the video is lost.
        current = self._get(
            f"{self.api_base}/videos",
            headers=self._oauth_headers(),
            params={"part": "snippet", "id": str(payload["video_id"]).strip()},
        )
        items = current.get("items", [])
        if not items:
            raise ValueError(f"No video found with id {str(payload['video_id']).strip()!r}.")
        snippet = dict(items[0].get("snippet", {}))
        snippet["title"] = str(payload["title"]).strip()
        try:
            with self._client() as client:
                response = client.put(
                    f"{self.api_base}/videos",
                    headers=self._oauth_headers(),
                    params={"part": "snippet"},
                    json={"id": str(payload["video_id"]).strip(), "snippet": snippet},
                )
        except Exception as exc:  # httpx.HTTPError — same shaping as _check_response
            from .base import IntegrationError

            raise IntegrationError(f"YouTube: network error calling videos.update: {exc}") from exc
        return self._check_response(response, f"{self.api_base}/videos")
