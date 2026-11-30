"""Common interface for UNIQUE AI integrations (Master Plan 1, Phase 12,
plan §11).

Every integration is a real client for its service's OFFICIAL API, over
plain HTTPS REST (``httpx`` — already a pinned dependency). No unofficial
scraping, no invented endpoints, and no browser automation: none of these
eight services needs it — every workflow below is served by a documented
REST endpoint (see ``documentation/integrations.md``).

Honesty rules enforced here, in code — not just in docs:

* Credentials come from the owner's per-person encrypted store
  FIRST (``security/api_keys.py``, Phase 9 — resolved per request
  through ``integrations.base.bind_key_resolver``), with environment
  variables as the documented legacy fallback — never hardcoded,
  never written to a file, never logged, never returned by any API
  response). The per-person store (Phase 9) is the primary source;
  the environment is the legacy fallback for keys the owner has not
  stored yet.
* ``status()`` can only report ``connected`` after a live
  ``test_connection()`` call succeeded with real credentials. With no
  credentials configured the status is ``needs-credentials``; with
  credentials but no successful test yet it is ``not-connected``; a
  failed test is ``error`` with the real provider error.
* Mutating actions (send / publish / delete / irreversible) are NEVER
  executed directly. They go through the two-step draft → confirm flow
  in :mod:`integrations.service`: a draft is created first, and the
  provider call happens only on a second, explicit confirm call
  carrying the draft id. There is deliberately no direct-send method
  on this interface.
* HTTP goes through the same egress helpers as the voice pipeline
  (``voice.proxy``): the proxy is passed explicitly with
  ``trust_env=False`` (this VM's ``NO_PROXY`` breaks httpx's env
  parsing) and TLS uses the system CA bundle (which honours
  ``SSL_CERT_FILE`` for the egress MITM CA). On a normal network both
  degrade gracefully — no proxy, system default TLS.
"""

from __future__ import annotations

import contextvars
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Iterator

import httpx

from security.memory_encryption import (
    MemoryEncryptionError,
    MemoryKeyMissingError,
)


# --- per-person key resolution (Master Plan 2 v3, Phase 9) --------------
# Integration clients used to read credentials ONLY from environment
# variables. Phase 9 wires the per-person encrypted store in front:
# when a request is served for an owner who has a stored key, the
# stored key wins; the environment variable is only the documented
# legacy fallback. The resolver is a context-local callable
# ``(env_var) -> str | None`` set per request by the API layer
# (``backend/main.py`` binds it from ``security/api_keys.py``) — it
# never leaks across requests, and when no resolver is bound the
# behaviour is exactly the old env-only behaviour.
_KEY_RESOLVER: contextvars.ContextVar[Callable[[str], str | None] | None] = (
    contextvars.ContextVar("unique_ai_key_resolver", default=None)
)


@contextmanager
def bind_key_resolver(
    resolver: Callable[[str], str | None] | None,
) -> Iterator[None]:
    """Bind a per-person key resolver for the duration of one call
    (one request's integration calls). ``None`` unbinds (env-only)."""
    token = _KEY_RESOLVER.set(resolver)
    try:
        yield
    finally:
        _KEY_RESOLVER.reset(token)


def resolve_env_value(env_var: str) -> str:
    """The credential value for ``env_var``: the owner's stored
    per-person key first (when a resolver is bound and has one),
    otherwise the environment variable (legacy fallback).

    A resolver failure means "no stored key" — EXCEPT a
    key/decryption failure (``MemoryKeyMissingError`` /
    ``MemoryEncryptionError``, e.g. a wrong or rotated
    ``UNIQUE_AI_MEMORY_KEY``), which propagates loudly instead of
    silently falling back to the environment value.
    """
    resolver = _KEY_RESOLVER.get()
    if resolver is not None:
        try:
            stored = resolver(env_var)
        except (MemoryKeyMissingError, MemoryEncryptionError):
            raise
        except Exception:
            stored = None
        if stored:
            return stored
    return os.environ.get(env_var, "")


class IntegrationError(Exception):
    """A live provider call failed — carries the real provider error."""


class NeedsCredentialsError(IntegrationError):
    """No credentials are configured for this integration."""

    def __init__(self, integration_name: str, missing: list[str]) -> None:
        self.integration_name = integration_name
        self.missing = list(missing)
        super().__init__(
            f"{integration_name} needs credentials before it can connect: "
            + ", ".join(missing)
            + ". Set them as environment variables (see "
            "documentation/integrations.md) — nothing is stored in the repo."
        )


class UnsupportedActionError(ValueError):
    """The requested action is not a workflow this integration offers."""


@dataclass(frozen=True)
class CredentialSpec:
    """One credential an integration needs, and where it comes from."""

    env_var: str
    label: str
    # True when the integration cannot do anything without it; False
    # when it only unlocks part of the surface (e.g. YouTube's API key
    # unlocks read/search while OAuth unlocks publishing workflows).
    required: bool = True
    where_to_get: str = ""
    # True when the value is a SECRET (an access token / API key the
    # per-person encrypted store can hold). False for identifiers
    # (e.g. WhatsApp's phone number ID): an identifier is not a
    # secret, the key store deliberately cannot hold it, and its
    # absence must not make the integration look "needs-credentials"
    # once the real secret is stored — it is still reported per-spec
    # (configured=false) and still blocks the live probe / workflow
    # via missing_credentials() / missing_for_workflow().
    secret: bool = True


@dataclass(frozen=True)
class WorkflowSpec:
    """One workflow an integration offers, honestly described."""

    action: str
    kind: str  # "read" (safe, executes immediately) or "mutating" (draft → confirm)
    label: str
    description: str
    # False when the workflow is documented but NOT executable yet
    # (e.g. YouTube video publishing needs a resumable-upload flow
    # that is not built in this phase) — the API refuses it with 400
    # and the reason, instead of pretending it works.
    available: bool = True
    unavailable_reason: str = ""
    # Environment variables that must be set for this workflow.
    requires_env: tuple[str, ...] = ()


@dataclass
class TestResult:
    """The outcome of one live ``test_connection()`` call."""

    status: str  # "connected" | "needs-credentials" | "error"
    detail: str
    # Provider account facts returned by the probe (id / name /
    # username only — never a token, never a secret).
    account: dict = field(default_factory=dict)


def _redact(payload: str, secrets: list[str]) -> str:
    """Strip credential values out of a provider error body before it
    is stored or returned (a token must never leak via an error)."""
    text = payload
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return text


class BaseIntegration:
    """One service's official-API client.

    Subclasses declare metadata (name, credentials, workflows) and
    implement ``_probe``, ``_read`` and ``_mutate`` with real REST
    calls. Everything else — credential gating, status, error shaping
    — lives here so no integration can accidentally fake a result.
    """

    name: str = ""
    display_name: str = ""
    api_name: str = ""
    api_base: str = ""
    docs_url: str = ""
    required_credentials: list[CredentialSpec] = []
    workflows: list[WorkflowSpec] = []

    # --- credentials -------------------------------------------------

    def missing_credentials(self) -> list[str]:
        """Environment variables (required ones) that are not set.

        A per-person stored key counts as set: the resolver runs
        first, so an owner with a stored key is never told they need
        credentials they already stored."""
        return [
            spec.env_var
            for spec in self.required_credentials
            if spec.required and not resolve_env_value(spec.env_var)
        ]

    def missing_secrets(self) -> list[str]:
        """Required SECRET credentials that are not set.

        Derived from ``missing_credentials()`` — so overrides are
        respected (YouTube's OR rule: either credential tier alone
        is enough) — filtered to secret specs only. This is what the
        list/detail STATUS uses: a stored per-person key lifts the
        status, and an unset identifier (WhatsApp's phone number ID,
        which the key store cannot hold) does not keep the
        integration stuck on "needs-credentials". The live probe and
        every workflow still gate on the full
        ``missing_credentials()`` / ``missing_for_workflow()`` — an
        unset identifier still refuses cleanly there, with its name
        in the error.
        """
        secret_vars = {
            spec.env_var for spec in self.required_credentials if spec.secret
        }
        return [var for var in self.missing_credentials() if var in secret_vars]

    def missing_for_workflow(self, workflow: WorkflowSpec) -> list[str]:
        return [
            var for var in workflow.requires_env if not resolve_env_value(var)
        ]

    def _require_credentials(self, workflow: WorkflowSpec | None = None) -> None:
        if workflow is not None:
            missing = self.missing_for_workflow(workflow)
            if missing:
                raise NeedsCredentialsError(self.display_name, missing)
            return
        missing = self.missing_credentials()
        if missing:
            raise NeedsCredentialsError(self.display_name, missing)

    def _credential(self, env_var: str) -> str:
        value = resolve_env_value(env_var)
        if not value:
            raise NeedsCredentialsError(self.display_name, [env_var])
        return value

    # --- HTTP ----------------------------------------------------------

    def _client(self) -> httpx.Client:
        """An httpx client that works behind this VM's egress proxy
        (see module docstring) and on a normal network alike."""
        from voice.proxy import default_ssl_context, resolve_proxy

        return httpx.Client(
            proxy=resolve_proxy(),
            trust_env=False,
            verify=default_ssl_context(),
            timeout=30.0,
        )

    def _get(self, url: str, headers: dict | None = None, params: dict | None = None) -> dict:
        try:
            with self._client() as client:
                response = client.get(url, headers=headers or {}, params=params)
        except httpx.HTTPError as exc:
            raise IntegrationError(
                f"{self.display_name}: network error calling {url.split('?')[0]}: {exc}"
            ) from exc
        return self._check_response(response, url)

    def _post(self, url: str, headers: dict | None = None, payload: dict | None = None) -> dict:
        try:
            with self._client() as client:
                response = client.post(url, headers=headers or {}, json=payload or {})
        except httpx.HTTPError as exc:
            raise IntegrationError(
                f"{self.display_name}: network error calling {url}: {exc}"
            ) from exc
        return self._check_response(response, url)

    def _patch(self, url: str, headers: dict | None = None, payload: dict | None = None) -> dict:
        try:
            with self._client() as client:
                response = client.patch(url, headers=headers or {}, json=payload or {})
        except httpx.HTTPError as exc:
            raise IntegrationError(
                f"{self.display_name}: network error calling {url}: {exc}"
            ) from exc
        return self._check_response(response, url)

    def _delete(self, url: str, headers: dict | None = None) -> dict:
        try:
            with self._client() as client:
                response = client.delete(url, headers=headers or {})
        except httpx.HTTPError as exc:
            raise IntegrationError(
                f"{self.display_name}: network error calling {url}: {exc}"
            ) from exc
        if response.status_code == 204:
            return {}
        return self._check_response(response, url)

    def _check_response(self, response: httpx.Response, url: str) -> dict:
        if 200 <= response.status_code < 300:
            if not response.content:
                return {}
            try:
                data = response.json()
            except ValueError:
                return {"raw": response.text[:500]}
            return data if isinstance(data, dict) else {"result": data}
        body = _redact(response.text[:500], self._secret_values())
        raise IntegrationError(
            f"{self.display_name}: provider returned HTTP "
            f"{response.status_code} for {url.split('?')[0]}: {body or '(empty body)'}"
        )

    def _secret_values(self) -> list[str]:
        return [
            resolve_env_value(spec.env_var)
            for spec in self.required_credentials
        ]

    @staticmethod
    def _account_summary(payload: dict, keys: tuple[str, ...] = ("id", "name", "username")) -> dict:
        """Only safe account facts out of a provider payload — never
        tokens, emails, or anything credential-shaped."""
        return {key: payload[key] for key in keys if key in payload and payload[key]}

    # --- interface -----------------------------------------------------

    def workflow_for(self, action: str) -> WorkflowSpec:
        for workflow in self.workflows:
            if workflow.action == action:
                return workflow
        raise UnsupportedActionError(
            f"{self.display_name} has no workflow {action!r}. "
            f"Available: {', '.join(w.action for w in self.workflows)}."
        )

    def read_actions(self) -> list[WorkflowSpec]:
        return [w for w in self.workflows if w.kind == "read" and w.available]

    def mutating_actions(self) -> list[WorkflowSpec]:
        return [w for w in self.workflows if w.kind == "mutating" and w.available]

    def test_connection(self) -> TestResult:
        """One live probe against the official API.

        Raises :class:`NeedsCredentialsError` when no credentials are
        configured (no network call is made) and
        :class:`IntegrationError` when the provider refuses the call.
        """
        self._require_credentials()
        account = self._probe()
        return TestResult(
            status="connected",
            detail=f"Live probe succeeded against {self.api_name}.",
            account=account,
        )

    def execute_read(self, action: str, params: dict | None = None) -> dict:
        """A read-only workflow — executes immediately (no confirmation
        needed: nothing is sent, published or deleted)."""
        workflow = self.workflow_for(action)
        if workflow.kind != "read":
            raise UnsupportedActionError(
                f"Workflow {action!r} is mutating — use draft → confirm, never a direct call."
            )
        if not workflow.available:
            raise UnsupportedActionError(
                f"Workflow {action!r} is not available yet: {workflow.unavailable_reason}"
            )
        self._require_credentials(workflow)
        return self._read(action, params or {})

    def execute_mutating(self, action: str, payload: dict) -> dict:
        """A mutating workflow — called ONLY from the confirm step of
        the draft → confirm flow (see integrations.service). There is
        no public direct-send path anywhere in the app."""
        workflow = self.workflow_for(action)
        if workflow.kind != "mutating":
            raise UnsupportedActionError(
                f"Workflow {action!r} is read-only — it does not go through draft → confirm."
            )
        if not workflow.available:
            raise UnsupportedActionError(
                f"Workflow {action!r} is not available yet: {workflow.unavailable_reason}"
            )
        self._require_credentials(workflow)
        self.validate_mutating_payload(action, payload)
        return self._mutate(action, payload)

    def validate_mutating_payload(self, action: str, payload: dict) -> None:
        """Check a draft's payload before it is stored (and again at
        confirm time). Subclasses override per action."""
        if not isinstance(payload, dict):
            raise ValueError("Payload must be a JSON object.")

    # --- provider calls (subclasses implement with real REST) --------

    def _probe(self) -> dict:
        raise NotImplementedError

    def _read(self, action: str, params: dict) -> dict:
        raise NotImplementedError

    def _mutate(self, action: str, payload: dict) -> dict:
        raise NotImplementedError

    # --- serialisation -------------------------------------------------

    def describe(self, status: str, last_test: dict | None = None) -> dict:
        return {
            "name": self.name,
            "display_name": self.display_name,
            "api": self.api_name,
            "api_base": self.api_base,
            "docs_url": self.docs_url,
            "status": status,
            "required_credentials": [
                {
                    "env_var": spec.env_var,
                    "label": spec.label,
                    "required": spec.required,
                    "configured": bool(resolve_env_value(spec.env_var)),
                    "where_to_get": spec.where_to_get,
                }
                for spec in self.required_credentials
            ],
            "workflows": [
                {
                    "action": w.action,
                    "kind": w.kind,
                    "label": w.label,
                    "description": w.description,
                    "available": w.available,
                    "unavailable_reason": w.unavailable_reason,
                    "requires_env": list(w.requires_env),
                    "credentials_configured": not self.missing_for_workflow(w),
                }
                for w in self.workflows
            ],
            "last_test": last_test,
        }
