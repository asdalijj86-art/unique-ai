"""Google Drive integration — official Google Drive API v3."""

from __future__ import annotations

from .base import BaseIntegration, CredentialSpec, WorkflowSpec


class DriveIntegration(BaseIntegration):
    name = "drive"
    display_name = "Google Drive"
    api_name = "Google Drive API v3"
    api_base = "https://www.googleapis.com/drive/v3"
    docs_url = "https://developers.google.com/drive/api"
    required_credentials = [
        CredentialSpec(
            "GOOGLE_DRIVE_ACCESS_TOKEN",
            "Google Drive OAuth 2.0 access token for the owner's account "
            "(drive scope — granted by the owner)",
            where_to_get="Google Cloud Console → OAuth 2.0 client → authorize the owner's Google account for the Drive scope.",
        ),
    ]
    workflows = [
        WorkflowSpec(
            "about", "read", "Account info",
            "Read the Drive account's user and storage quota.",
            requires_env=("GOOGLE_DRIVE_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "search_files", "read", "Search files",
            "Search files by name (Drive query syntax, e.g. \"name contains 'report'\").",
            requires_env=("GOOGLE_DRIVE_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "list_files", "read", "List files",
            "List the most recent files (id, name, type, modified time).",
            requires_env=("GOOGLE_DRIVE_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "create_folder", "mutating", "Create a folder",
            "Create a folder in Drive. Draft → confirm only.",
            requires_env=("GOOGLE_DRIVE_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "rename_file", "mutating", "Rename a file",
            "Rename a file by id. Draft → confirm only.",
            requires_env=("GOOGLE_DRIVE_ACCESS_TOKEN",),
        ),
    ]

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._credential('GOOGLE_DRIVE_ACCESS_TOKEN')}"}

    def _probe(self) -> dict:
        data = self._get(
            f"{self.api_base}/about",
            headers=self._headers(),
            params={"fields": "user"},
        )
        user = data.get("user", {}) if isinstance(data, dict) else {}
        return self._account_summary(user, ("displayName", "emailAddress"))

    def _read(self, action: str, params: dict) -> dict:
        if action == "about":
            return self._probe()
        if action == "search_files":
            query = str(params.get("q", "") or params.get("query", "")).strip()
            if not query:
                raise ValueError("Search needs a 'q' parameter (Drive query, e.g. \"name contains 'report'\").")
            return self._get(
                f"{self.api_base}/files",
                headers=self._headers(),
                params={"q": query, "fields": "files(id,name,mimeType,modifiedTime)", "pageSize": "10"},
            )
        if action == "list_files":
            return self._get(
                f"{self.api_base}/files",
                headers=self._headers(),
                params={"fields": "files(id,name,mimeType,modifiedTime)", "pageSize": "10", "orderBy": "modifiedTime desc"},
            )
        raise ValueError(f"Unknown read action {action!r}.")

    def validate_mutating_payload(self, action: str, payload: dict) -> None:
        super().validate_mutating_payload(action, payload)
        if action == "create_folder":
            if not str(payload.get("name", "")).strip():
                raise ValueError("Payload 'name' must not be empty.")
        if action == "rename_file":
            if not str(payload.get("file_id", "")).strip():
                raise ValueError("Payload 'file_id' must not be empty.")
            if not str(payload.get("name", "")).strip():
                raise ValueError("Payload 'name' must not be empty.")

    def _mutate(self, action: str, payload: dict) -> dict:
        if action == "create_folder":
            return self._post(
                f"{self.api_base}/files",
                headers=self._headers(),
                payload={
                    "name": str(payload["name"]).strip(),
                    "mimeType": "application/vnd.google-apps.folder",
                },
            )
        if action == "rename_file":
            return self._patch(
                f"{self.api_base}/files/{str(payload['file_id']).strip()}",
                headers=self._headers(),
                payload={"name": str(payload["name"]).strip()},
            )
        raise ValueError(f"Unknown mutating action {action!r}.")
