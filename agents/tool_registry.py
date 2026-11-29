"""Permission-checked tool surface (Master Plan 2 v3, Phase 5 +
supplement §5 — Tool Registry).

The supplement requires every tool to be registered with a name and
purpose, input/output schema, permission requirements, timeout, error
handling, logging and test cases — and unauthorised tool calls to be
blocked. This module is that registry. It does NOT invent a second
tool list or a second permission system:

- The tools themselves are the ONE shared list from
  ``core_brain.tools.default_tools`` — the exact implementations the
  Core Brain calls. This registry only adds the permission-checked
  call surface around them.
- Permissions are the Phase 13 six named permissions
  (``security.permissions``) — the same rule the task engine and the
  workspaces enforce. Agents can never change their own permissions
  (amendments §C V3-9); the registry only READS them.

Every tool entry carries:

- ``name`` + ``purpose`` (what it is for),
- ``input_schema`` (argument name → type name, validated by the
  shared ``ToolRegistry`` before anything runs) and ``output_schema``
  (what a successful call returns, in words),
- ``permission`` (the one Phase 13 permission the calling agent must
  hold),
- ``timeout_seconds`` (enforced with a real wall-clock timeout — a
  call that overruns it fails loudly as ``tool.timeout`` instead of
  hanging the request; the underlying ``run_code`` timeout of at most
  30 s fires first for code, so the registry's 35 s is the outer
  guard),
- ``test_case`` (the test that proves the tool, by name — the tests
  live in ``tests/test_phase5_seven_agents.py``).

Logging: every call, denial, failure and timeout is written to the
audit log (``tool.call`` / ``tool.denied`` / ``tool.failed`` /
``tool.timeout``) with the agent, the tool and the reason — the
supplement's "logs hold the real events" requirement.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from dataclasses import dataclass

from sqlalchemy.orm import Session as SASession

from agents.roster import normalize_agent_name
from core_brain.tools import ToolError, ToolRegistry, default_tools
from security.audit import write_audit_log
from security.permissions import (
    deny_audit,
    has_permission,
    validate_permission,
)

AUDIT_TOOL_CALL = "tool.call"
AUDIT_TOOL_DENIED = "tool.denied"
AUDIT_TOOL_FAILED = "tool.failed"
AUDIT_TOOL_TIMEOUT = "tool.timeout"


class ToolRegistryError(ValueError):
    """A permission-checked tool call failed (message is safe to show)."""


class ToolNotFound(ToolRegistryError):
    """The named tool is not registered. Maps to HTTP 404."""


class ToolPermissionDenied(ToolRegistryError):
    """The calling agent lacks the tool's permission (or a non-owner
    asked for owner-only ``run_code``). Maps to HTTP 403, audited."""


class ToolCallFailed(ToolRegistryError):
    """The tool ran and failed (bad arguments, missing file, code
    error…). Maps to HTTP 502 at the API layer — an honest failure,
    never a fabricated result."""


class ToolTimeout(ToolRegistryError):
    """The tool overran its registered timeout. Maps to HTTP 504."""


@dataclass(frozen=True)
class ToolEntry:
    """One registered tool: purpose, schemas, permission, timeout,
    and the test case that proves it."""

    name: str
    purpose: str
    input_schema: dict[str, str]
    output_schema: str
    permission: str
    timeout_seconds: int
    test_case: str

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "purpose": self.purpose,
            "input_schema": dict(self.input_schema),
            "output_schema": self.output_schema,
            "permission": self.permission,
            "timeout_seconds": self.timeout_seconds,
            "test_case": self.test_case,
        }


# The registered tools — the shared implementations, with the
# supplement §5 metadata attached. ``run_code`` keeps the brain's
# owner-only rule on top of its ``tasks`` permission: only the owner
# may run code, whoever asks.
TOOL_ENTRIES: tuple[ToolEntry, ...] = (
    ToolEntry(
        name="read_document",
        purpose=(
            "Read a plain-text (.txt) or Markdown (.md) document under "
            "the allowed directory, for ATLAS document work."
        ),
        input_schema={"path": "str"},
        output_schema="The document's text content.",
        permission="files",
        timeout_seconds=30,
        test_case=(
            "tests/test_phase5_seven_agents.py::"
            "test_tool_read_document_returns_real_content — call with "
            "a real .md file; returns its text. Missing file → honest "
            "ToolError, no fabricated content."
        ),
    ),
    ToolEntry(
        name="run_code",
        purpose=(
            "Run owner-authorized Python code (python3 -c only, no "
            "shell) for NEXUS coding work."
        ),
        input_schema={"code": "str"},
        output_schema="The standard output of the Python run.",
        permission="tasks",
        timeout_seconds=35,
        test_case=(
            "tests/test_phase5_seven_agents.py::"
            "test_tool_run_code_returns_real_output — run "
            "print(2 + 2) → '4'. Non-owner callers are refused."
        ),
    ),
)

_ENTRIES_BY_NAME: dict[str, ToolEntry] = {e.name: e for e in TOOL_ENTRIES}


def get_tool_entry(name: str) -> ToolEntry:
    """The registry entry for ``name``; raises ToolNotFound."""
    entry = _ENTRIES_BY_NAME.get((name or "").strip())
    if entry is None:
        raise ToolNotFound(
            f"Unknown tool {name!r}. Registered tools: "
            + ", ".join(sorted(_ENTRIES_BY_NAME))
            + "."
        )
    return entry


def list_tool_entries() -> list[ToolEntry]:
    """All registered tools, in registration order."""
    return list(TOOL_ENTRIES)


class PermissionCheckedToolRegistry:
    """Call the shared tools with a permission check, a timeout and
    an audit trail. One instance per call site; the underlying
    ``ToolRegistry`` is the shared one from ``default_tools``."""

    def __init__(self, tools: ToolRegistry | None = None, documents_base_dir: str | None = None) -> None:
        self._tools = tools or default_tools(documents_base_dir)

    # -- reads ------------------------------------------------------------

    def describe(self) -> list[dict]:
        """Every registered tool with its full §5 metadata."""
        return [entry.as_dict() for entry in TOOL_ENTRIES]

    # -- calls ------------------------------------------------------------

    def call(
        self,
        db: SASession,
        user_id: int,
        tool_name: str,
        args: dict | None = None,
        agent_name: str | None = None,
        is_owner: bool = True,
        ip_address: str | None = None,
    ):
        """Call one tool as ``agent_name`` (or as the owner directly
        when ``agent_name`` is None).

        - An agent that lacks the tool's permission is refused with
          :class:`ToolPermissionDenied` (403 + ``tool.denied`` audit).
          Agents can never grant themselves the permission — the
          check reads the Phase 13 store, which only the owner can
          change.
        - ``run_code`` additionally requires ``is_owner`` (the brain's
          owner-only rule, kept here too).
        - Bad arguments, a missing file or a code error raises
          :class:`ToolCallFailed` (audited, honest text).
        - A call that overruns ``timeout_seconds`` raises
          :class:`ToolTimeout` (audited).
        """
        entry = get_tool_entry(tool_name)
        agent = None
        if agent_name is not None:
            agent = normalize_agent_name(agent_name)
            permission = validate_permission(entry.permission)
            if not has_permission(db, user_id, agent, permission):
                deny_audit(
                    db, user_id, agent, permission, f"call tool {entry.name!r}"
                )
                write_audit_log(
                    db,
                    AUDIT_TOOL_DENIED,
                    user_id=user_id,
                    detail=(
                        f"Agent {agent} was refused tool {entry.name!r}: "
                        f"permission {permission!r} is revoked."
                    ),
                    ip_address=ip_address,
                )
                raise ToolPermissionDenied(
                    f"Agent {agent} does not have the {entry.permission!r} "
                    f"permission for tool {entry.name!r}. The owner can "
                    "grant it in the Security panel."
                )
        if entry.name == "run_code" and not is_owner:
            write_audit_log(
                db,
                AUDIT_TOOL_DENIED,
                user_id=user_id,
                detail=(
                    f"Tool 'run_code' refused for "
                    f"{agent or 'non-owner caller'}: only the owner may "
                    "run code."
                ),
                ip_address=ip_address,
            )
            raise ToolPermissionDenied(
                "Only the owner may run code (tool 'run_code')."
            )
        args = dict(args or {})
        try:
            result = self._call_with_timeout(entry, args)
        except ToolTimeout as exc:
            write_audit_log(
                db,
                AUDIT_TOOL_TIMEOUT,
                user_id=user_id,
                detail=(
                    f"Tool {entry.name!r} called by {agent or 'owner'} "
                    f"timed out after {entry.timeout_seconds}s."
                ),
                ip_address=ip_address,
            )
            raise
        except ToolCallFailed as exc:
            write_audit_log(
                db,
                AUDIT_TOOL_FAILED,
                user_id=user_id,
                detail=(
                    f"Tool {entry.name!r} called by {agent or 'owner'} "
                    f"failed: {exc}"
                ),
                ip_address=ip_address,
            )
            raise
        write_audit_log(
            db,
            AUDIT_TOOL_CALL,
            user_id=user_id,
            detail=(
                f"Tool {entry.name!r} called by {agent or 'owner'} "
                f"(args: {sorted(args)})."
            ),
            ip_address=ip_address,
        )
        return result

    def _call_with_timeout(self, entry: ToolEntry, args: dict):
        """Run the tool with a real wall-clock timeout.

        The executor is shut down without waiting on a timeout so the
        request fails fast; the runaway thread (if any) is abandoned,
        never allowed to hold the API call open. For the registered
        tools this guard essentially never fires — ``run_code`` has
        its own ≤30 s timeout and ``read_document`` is a local file
        read — but the limit is enforced, not just documented.
        """
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tool-call")
        future = executor.submit(self._tools.call, entry.name, args)
        try:
            return future.result(timeout=entry.timeout_seconds)
        except FuturesTimeoutError as exc:
            executor.shutdown(wait=False, cancel_futures=True)
            raise ToolTimeout(
                f"Tool {entry.name!r} exceeded its {entry.timeout_seconds}s "
                "timeout."
            ) from exc
        except ToolError as exc:
            raise ToolCallFailed(str(exc)) from exc
        finally:
            executor.shutdown(wait=False)
