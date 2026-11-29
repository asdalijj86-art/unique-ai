"""Calendar integration — official Google Calendar API v3."""

from __future__ import annotations

from datetime import datetime, timezone

from .base import BaseIntegration, CredentialSpec, WorkflowSpec


class CalendarIntegration(BaseIntegration):
    name = "calendar"
    display_name = "Calendar"
    api_name = "Google Calendar API v3"
    api_base = "https://www.googleapis.com/calendar/v3"
    docs_url = "https://developers.google.com/calendar/api"
    required_credentials = [
        CredentialSpec(
            "GOOGLE_CALENDAR_ACCESS_TOKEN",
            "Google Calendar OAuth 2.0 access token for the owner's account "
            "(calendar scope — granted by the owner)",
            where_to_get="Google Cloud Console → OAuth 2.0 client → authorize the owner's Google account for the Calendar scope.",
        ),
    ]
    workflows = [
        WorkflowSpec(
            "list_calendars", "read", "List calendars",
            "List the owner's calendars.",
            requires_env=("GOOGLE_CALENDAR_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "list_events", "read", "List upcoming events",
            "List upcoming events on the primary calendar.",
            requires_env=("GOOGLE_CALENDAR_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "create_event", "mutating", "Create an event",
            "Create an event on the primary calendar. Draft → confirm only.",
            requires_env=("GOOGLE_CALENDAR_ACCESS_TOKEN",),
        ),
        WorkflowSpec(
            "delete_event", "mutating", "Delete an event",
            "Delete an event by id — irreversible. Draft → confirm only.",
            requires_env=("GOOGLE_CALENDAR_ACCESS_TOKEN",),
        ),
    ]

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._credential('GOOGLE_CALENDAR_ACCESS_TOKEN')}"}

    def _probe(self) -> dict:
        data = self._get(
            f"{self.api_base}/users/me/calendarList",
            headers=self._headers(),
            params={"maxResults": "1"},
        )
        items = data.get("items", [])
        if items:
            return {"id": items[0].get("id"), "summary": items[0].get("summary")}
        return {}

    def _read(self, action: str, params: dict) -> dict:
        if action == "list_calendars":
            return self._get(
                f"{self.api_base}/users/me/calendarList",
                headers=self._headers(),
                params={"maxResults": "10"},
            )
        if action == "list_events":
            now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            return self._get(
                f"{self.api_base}/calendars/primary/events",
                headers=self._headers(),
                params={
                    "timeMin": now,
                    "maxResults": "10",
                    "singleEvents": "true",
                    "orderBy": "startTime",
                },
            )
        raise ValueError(f"Unknown read action {action!r}.")

    def validate_mutating_payload(self, action: str, payload: dict) -> None:
        super().validate_mutating_payload(action, payload)
        if action == "create_event":
            if not str(payload.get("summary", "")).strip():
                raise ValueError("Payload 'summary' must not be empty.")
            for key in ("start", "end"):
                value = str(payload.get(key, "")).strip()
                if not value:
                    raise ValueError(f"Payload '{key}' must be an ISO 8601 date-time, e.g. 2026-12-01T09:00:00+04:00.")
                try:
                    datetime.fromisoformat(value.replace("Z", "+00:00"))
                except ValueError as exc:
                    raise ValueError(f"Payload '{key}' is not a valid ISO 8601 date-time: {value!r}.") from exc
        if action == "delete_event":
            if not str(payload.get("event_id", "")).strip():
                raise ValueError("Payload 'event_id' must not be empty.")

    def _mutate(self, action: str, payload: dict) -> dict:
        if action == "create_event":
            body = {
                "summary": str(payload["summary"]).strip(),
                "start": {"dateTime": str(payload["start"]).strip()},
                "end": {"dateTime": str(payload["end"]).strip()},
            }
            if payload.get("description"):
                body["description"] = str(payload["description"]).strip()
            if payload.get("location"):
                body["location"] = str(payload["location"]).strip()
            return self._post(
                f"{self.api_base}/calendars/primary/events",
                headers=self._headers(),
                payload=body,
            )
        if action == "delete_event":
            return self._delete(
                f"{self.api_base}/calendars/primary/events/{str(payload['event_id']).strip()}",
                headers=self._headers(),
            )
        raise ValueError(f"Unknown mutating action {action!r}.")
