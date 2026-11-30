"""WhatsApp integration — official WhatsApp Business Cloud API
(Meta Graph API v19.0).

Reading messages is NOT a pull API here: the Cloud API delivers
incoming messages to the owner's webhook, so there is no honest
``read_messages`` workflow to offer — the workflows below are the
ones the official API actually provides over REST. Sending goes
through the draft → confirm flow (see integrations.service).
"""

from __future__ import annotations

from .base import BaseIntegration, CredentialSpec, WorkflowSpec


class WhatsAppIntegration(BaseIntegration):
    name = "whatsapp"
    display_name = "WhatsApp"
    api_name = "WhatsApp Business Cloud API (Meta Graph API v19.0)"
    api_base = "https://graph.facebook.com/v19.0"
    docs_url = "https://developers.facebook.com/docs/whatsapp/cloud-api"
    required_credentials = [
        CredentialSpec(
            "WHATSAPP_ACCESS_TOKEN",
            "WhatsApp Business access token (Meta developer app, "
            "whatsapp_business_messaging permission)",
            where_to_get="Meta for Developers → your WhatsApp app → API Setup → temporary/permanent access token.",
        ),
        CredentialSpec(
            "WHATSAPP_PHONE_NUMBER_ID",
            "WhatsApp Business phone number ID (not the phone number itself)",
            where_to_get="Meta for Developers → your WhatsApp app → API Setup → Phone number ID.",
            # An identifier, not a secret: the per-person encrypted key
            # store cannot hold it (Phase 9), and its absence must not
            # keep the status on "needs-credentials" once the access
            # token is stored. It still blocks the live probe and every
            # workflow until set (env var).
            secret=False,
        ),
    ]
    workflows = [
        WorkflowSpec(
            "phone_number_info", "read", "Phone number info",
            "Read the registered business phone number's display name and verification state.",
            requires_env=("WHATSAPP_ACCESS_TOKEN", "WHATSAPP_PHONE_NUMBER_ID"),
        ),
        WorkflowSpec(
            "send_message", "mutating", "Send a WhatsApp message",
            "Send a text message to a recipient phone number (E.164, e.g. +968…). "
            "Draft → confirm only; never sent without the owner's explicit confirmation.",
            requires_env=("WHATSAPP_ACCESS_TOKEN", "WHATSAPP_PHONE_NUMBER_ID"),
        ),
    ]

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._credential('WHATSAPP_ACCESS_TOKEN')}"}

    def _phone_number_id(self) -> str:
        return self._credential("WHATSAPP_PHONE_NUMBER_ID")

    def _probe(self) -> dict:
        data = self._get(
            f"{self.api_base}/{self._phone_number_id()}",
            headers=self._headers(),
            params={"fields": "display_phone_number,verified_name"},
        )
        return self._account_summary(
            data, ("id", "display_phone_number", "verified_name")
        )

    def _read(self, action: str, params: dict) -> dict:
        if action == "phone_number_info":
            return self._probe()
        raise ValueError(f"Unknown read action {action!r}.")

    def validate_mutating_payload(self, action: str, payload: dict) -> None:
        super().validate_mutating_payload(action, payload)
        if action == "send_message":
            to = str(payload.get("to", "")).strip()
            body = str(payload.get("body", "")).strip()
            if not to.startswith("+") or len(to) < 8:
                raise ValueError("Payload 'to' must be a phone number in E.164 format, e.g. +96812345678.")
            if not body:
                raise ValueError("Payload 'body' must not be empty.")
            if len(body) > 4096:
                raise ValueError("Payload 'body' must be at most 4096 characters.")

    def _mutate(self, action: str, payload: dict) -> dict:
        if action == "send_message":
            return self._post(
                f"{self.api_base}/{self._phone_number_id()}/messages",
                headers=self._headers(),
                payload={
                    "messaging_product": "whatsapp",
                    "recipient_type": "individual",
                    "to": str(payload["to"]).strip(),
                    "type": "text",
                    "text": {"preview_url": False, "body": str(payload["body"]).strip()},
                },
            )
        raise ValueError(f"Unknown mutating action {action!r}.")
