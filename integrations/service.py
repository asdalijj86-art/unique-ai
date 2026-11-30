"""Integration service — honest statuses + the two-step confirmation
flow (Master Plan 1, Phase 12, plan §11).

Statuses (computed from real checks only — never stored as a claim):

* ``needs-credentials`` — a required SECRET credential is not
  configured (per-person stored key or env var). An unset
  identifier (WhatsApp's phone number ID) is reported per-spec and
  still blocks the live probe, but does not keep the status here.
* ``not-connected`` — credentials are configured but no live test has
  succeeded yet.
* ``connected`` — the last live ``test_connection()`` succeeded.
* ``error`` — the last live test failed, with the real provider error.

Drafts live in memory on this app instance (one dict, keyed by draft
id). They are NOT persisted to the database in this phase — a draft
is an in-flight confirmation, and Phase 13 owns durable security
state. A restart drops pending drafts, which is the safe direction:
nothing can be confirmed that the owner did not create in this run.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .base import (
    BaseIntegration,
    IntegrationError,
    NeedsCredentialsError,
    TestResult,
    UnsupportedActionError,
)
from .registry import build_registry


class IntegrationNotFound(ValueError):
    pass


class DraftNotFound(ValueError):
    pass


class DraftNotPending(ValueError):
    pass


@dataclass
class Draft:
    id: str
    integration: str
    action: str
    payload: dict
    owner_id: int
    status: str = "pending"  # pending | executed | failed
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    result: dict | None = None
    error: str | None = None

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "integration": self.integration,
            "action": self.action,
            "payload": self.payload,
            "status": self.status,
            "created_at": self.created_at,
            "result": self.result,
            "error": self.error,
        }


class IntegrationService:
    """Owns the registry, the last-test record per integration, and
    the pending drafts. One instance per app (``app.state``)."""

    def __init__(self, registry: dict[str, BaseIntegration] | None = None) -> None:
        self._registry = registry or build_registry()
        self._last_test: dict[str, dict] = {}
        self._drafts: dict[str, Draft] = {}

    # --- lookup ----------------------------------------------------------

    def get(self, name: str) -> BaseIntegration:
        key = (name or "").strip().lower()
        try:
            return self._registry[key]
        except KeyError as exc:
            raise IntegrationNotFound(
                f"Unknown integration {name!r}. Available: "
                + ", ".join(self._registry)
                + "."
            ) from exc

    def status_of(self, integration: BaseIntegration) -> str:
        # Only a missing SECRET keeps the status on
        # "needs-credentials": an unset identifier (WhatsApp's phone
        # number ID) is reported per-spec and still blocks the live
        # probe, but must not hide a stored key (Phase 9).
        if integration.missing_secrets():
            return "needs-credentials"
        last = self._last_test.get(integration.name)
        if last is None:
            return "not-connected"
        return last["status"]

    # --- listing ---------------------------------------------------------

    def list_integrations(self) -> list[dict]:
        return [
            integration.describe(
                self.status_of(integration),
                self._last_test.get(integration.name),
            )
            for integration in self._registry.values()
        ]

    def detail(self, name: str) -> dict:
        integration = self.get(name)
        return integration.describe(
            self.status_of(integration),
            self._last_test.get(integration.name),
        )

    # --- live test ---------------------------------------------------------

    def test(self, name: str) -> dict:
        """One live ``test_connection()``. Records the outcome so the
        status can only become ``connected`` on a real success."""
        integration = self.get(name)
        try:
            result: TestResult = integration.test_connection()
        except NeedsCredentialsError as exc:
            record = {
                "status": "needs-credentials",
                "detail": str(exc),
                "missing": exc.missing,
                "account": {},
                "tested_at": datetime.now(timezone.utc).isoformat(),
            }
            self._last_test[integration.name] = record
            raise
        except IntegrationError as exc:
            record = {
                "status": "error",
                "detail": str(exc),
                "account": {},
                "tested_at": datetime.now(timezone.utc).isoformat(),
            }
            self._last_test[integration.name] = record
            raise
        record = {
            "status": "connected",
            "detail": result.detail,
            "account": result.account,
            "tested_at": datetime.now(timezone.utc).isoformat(),
        }
        self._last_test[integration.name] = record
        return {"name": integration.name, **record}

    # --- read-only workflows ----------------------------------------------

    def execute_read(self, name: str, action: str, params: dict | None = None) -> dict:
        integration = self.get(name)
        return integration.execute_read(action, params or {})

    # --- draft → confirm (mutating workflows only) ------------------------

    def create_draft(
        self, name: str, action: str, payload: dict, owner_id: int
    ) -> Draft:
        integration = self.get(name)
        workflow = integration.workflow_for(action)
        if workflow.kind != "mutating":
            raise UnsupportedActionError(
                f"Workflow {action!r} is read-only — it does not go through "
                "draft → confirm."
            )
        if not workflow.available:
            raise UnsupportedActionError(
                f"Workflow {action!r} is not available yet: {workflow.unavailable_reason}"
            )
        # Payload is validated NOW (so a bad draft can never be stored)
        # and again at confirm time inside execute_mutating.
        integration.validate_mutating_payload(action, payload or {})
        draft = Draft(
            id=secrets.token_hex(12),
            integration=integration.name,
            action=action,
            payload=dict(payload or {}),
            owner_id=owner_id,
        )
        self._drafts[draft.id] = draft
        return draft

    def get_draft(self, draft_id: str) -> Draft:
        try:
            return self._drafts[draft_id]
        except KeyError as exc:
            raise DraftNotFound(f"Unknown draft {draft_id!r}.") from exc

    def list_drafts(self, owner_id: int) -> list[dict]:
        return [
            draft.as_dict()
            for draft in self._drafts.values()
            if draft.owner_id == owner_id
        ]

    def confirm_draft(self, name: str, draft_id: str, owner_id: int) -> Draft:
        """The second, explicit step. Executes the provider call ONLY
        now. A draft that is not pending, belongs to another
        integration, or belongs to another owner is refused."""
        integration = self.get(name)
        draft = self.get_draft(draft_id)
        if draft.integration != integration.name:
            raise DraftNotFound(
                f"Draft {draft_id!r} belongs to {draft.integration!r}, not {name!r}."
            )
        if draft.owner_id != owner_id:
            raise DraftNotFound(f"Unknown draft {draft_id!r}.")
        if draft.status != "pending":
            raise DraftNotPending(
                f"Draft {draft_id!r} is already {draft.status} — it cannot be confirmed again."
            )
        try:
            result = integration.execute_mutating(draft.action, draft.payload)
        except NeedsCredentialsError as exc:
            # Honest refusal, draft stays pending: the owner can add
            # credentials and confirm the same draft later.
            draft.error = str(exc)
            raise
        except (IntegrationError, ValueError) as exc:
            draft.status = "failed"
            draft.error = str(exc)
            raise
        draft.status = "executed"
        draft.result = result
        draft.error = None
        return draft
