"""Gmail integration — official Gmail API v1.

STANDING USER BOUNDARY (absolute): Gmail must never be read, sent,
drafted or retrieved without the owner's explicit permission EACH
time. This module is real client code + credential gating + the
confirmation flow, and it ships as ``needs-credentials`` /
``needs owner authorization`` — it is never connected to his real
account by this build, no OAuth flow is attempted here, and no Gmail
connector or token from anywhere in this environment is used.
"""

from __future__ import annotations

import base64

from .base import BaseIntegration, CredentialSpec, WorkflowSpec


class GmailIntegration(BaseIntegration):
    name = "gmail"
    display_name = "Gmail"
    api_name = "Gmail API v1"
    api_base = "https://gmail.googleapis.com/gmail/v1"
    docs_url = "https://developers.google.com/gmail/api"
    required_credentials = [
        CredentialSpec(
            "GMAIL_ACCESS_TOKEN",
            "Gmail OAuth 2.0 access token for the owner's account "
            "(gmail.readonly / gmail.send scopes as needed — granted "
            "by the owner, per action, each time)",
            where_to_get="Google Cloud Console → OAuth 2.0 client → authorize the owner's Google account. "
            "The owner grants this explicitly each time Gmail is used — never stored here.",
        ),
    ]
    workflows = [
        WorkflowSpec(
            "profile_info", "read", "Profile info",
            "Read the account address and total message count.",
            requires_env=("GMAIL_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "search_messages", "read", "Search messages",
            "Search messages by Gmail query (e.g. 'from:example.com'). Returns ids + snippets only.",
            requires_env=("GMAIL_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "read_message", "read", "Read one message",
            "Read one message's headers + snippet by id.",
            requires_env=("GMAIL_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "send_message", "mutating", "Send an email",
            "Send an email (to / subject / body). Draft → confirm only, and only with the owner's "
            "explicit per-action permission — the standing Gmail boundary.",
            requires_env=("GMAIL_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "create_draft", "mutating", "Create a Gmail draft",
            "Save an email as a Gmail draft (not sent). Draft → confirm only, owner permission each time.",
            requires_env=("GMAIL_ACCESS_TOKEN",),
        ),
    ]

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._credential('GMAIL_ACCESS_TOKEN')}"}

    def _probe(self) -> dict:
        data = self._get(f"{self.api_base}/users/me/profile", headers=self._headers())
        return {
            key: data[key]
            for key in ("emailAddress", "messagesTotal")
            if key in data
        }

    def _read(self, action: str, params: dict) -> dict:
        if action == "profile_info":
            return self._probe()
        if action == "search_messages":
            query = str(params.get("q", "") or params.get("query", "")).strip()
            if not query:
                raise ValueError("Search needs a 'q' parameter.")
            return self._get(
                f"{self.api_base}/users/me/messages",
                headers=self._headers(),
                params={"q": query, "maxResults": "5"},
            )
        if action == "read_message":
            message_id = str(params.get("message_id", "") or params.get("id", "")).strip()
            if not message_id:
                raise ValueError("Read needs a 'message_id' parameter.")
            return self._get(
                f"{self.api_base}/users/me/messages/{message_id}",
                headers=self._headers(),
                params={"format": "metadata"},
            )
        raise ValueError(f"Unknown read action {action!r}.")

    @staticmethod
    def _raw_message(payload: dict) -> str:
        """Build the RFC 822 message Gmail's send/drafts endpoints need,
        base64url-encoded. Only the fields the owner put in the draft."""
        lines = [
            f"To: {str(payload['to']).strip()}",
            f"Subject: {str(payload.get('subject', '')).strip()}",
            "Content-Type: text/plain; charset=utf-8",
            "",
            str(payload.get("body", "")).strip(),
        ]
        return base64.urlsafe_b64encode("\r\n".join(lines).encode("utf-8")).decode("ascii")

    def validate_mutating_payload(self, action: str, payload: dict) -> None:
        super().validate_mutating_payload(action, payload)
        if action in ("send_message", "create_draft"):
            to = str(payload.get("to", "")).strip()
            if "@" not in to or not to:
                raise ValueError("Payload 'to' must be an email address.")
            if not str(payload.get("subject", "")).strip() and not str(payload.get("body", "")).strip():
                raise ValueError("Payload needs a 'subject' or a 'body'.")

    def _mutate(self, action: str, payload: dict) -> dict:
        raw = {"raw": self._raw_message(payload)}
        if action == "send_message":
            return self._post(
                f"{self.api_base}/users/me/messages/send",
                headers=self._headers(),
                payload=raw,
            )
        if action == "create_draft":
            return self._post(
                f"{self.api_base}/users/me/drafts",
                headers=self._headers(),
                payload={"message": raw},
            )
        raise ValueError(f"Unknown mutating action {action!r}.")
