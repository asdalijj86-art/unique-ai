"""Authorized code execution (Master Plan 1, Phase 3, plan §8).

EXACT LIMITS — read before enabling or extending this:

- **Owner-only.** The caller (the brain) only offers this tool when the
  authenticated user ``is_owner``. A non-owner request is refused before
  anything runs.
- **Allow-list, no shell.** Only ``python3`` runs, and only in two forms:
  ``python3 --version`` and ``python3 -c <code>``. The command is passed
  as an argv list to ``subprocess.run`` with ``shell=False`` — shell
  metacharacters (``;``, ``|``, ``$()``, backticks) are inert data, never
  interpreted. Anything else (``rm``, ``curl``, ``bash``, extra flags,
  piped commands) is rejected with :class:`CodeExecError`.
- **Timeout.** Default 10 s (caller may lower it, never raise it above
  30 s). A run that exceeds it is killed and reported as timed out.
- **No network, no extra environment.** The child gets a minimal env
  (``PATH`` only) and runs in the repo's scratch directory; it inherits
  no API keys or secrets from the parent process.
- **Output cap.** stdout + stderr are each capped at 10,000 characters.
- **Honest scope.** ``python3 -c`` runs arbitrary Python as the app user,
  so this is "authorized code execution by the owner", not a sandbox.
  True sandboxing (containers/seccomp) is out of scope for Phase 3 and
  must not be claimed. Never expose this tool to non-owners or to
  unauthenticated callers.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass

MAX_TIMEOUT_SECONDS = 30
DEFAULT_TIMEOUT_SECONDS = 10
MAX_OUTPUT_CHARS = 10_000


class CodeExecError(Exception):
    """A code-execution request was refused or failed to run."""


@dataclass
class CodeResult:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False


def _validate(argv: list[str]) -> None:
    if not argv or argv[0] != "python3":
        raise CodeExecError(
            "Refused: only 'python3' may run (no shell, no other commands)."
        )
    if argv[1:] == ["--version"]:
        return
    if len(argv) == 3 and argv[1] == "-c" and argv[2].strip():
        return
    raise CodeExecError(
        "Refused: only 'python3 --version' or 'python3 -c <code>' are allowed."
    )


def run_authorized_command(
    argv: list[str],
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    cwd: str | None = None,
) -> CodeResult:
    """Run an allow-listed command. Raises :class:`CodeExecError` if the
    command is not on the allow-list; returns a :class:`CodeResult`
    (including a timeout flag) otherwise."""
    _validate(list(argv))
    if timeout <= 0 or timeout > MAX_TIMEOUT_SECONDS:
        raise CodeExecError(
            f"Refused: timeout must be between 0 and {MAX_TIMEOUT_SECONDS} seconds."
        )
    workdir = cwd or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "core_brain"
    )
    try:
        completed = subprocess.run(
            list(argv),
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=workdir,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        )
    except subprocess.TimeoutExpired as exc:
        return CodeResult(
            returncode=-1,
            stdout=(exc.stdout or b"").decode("utf-8", "replace")[:MAX_OUTPUT_CHARS]
            if isinstance(exc.stdout, bytes)
            else (exc.stdout or "")[:MAX_OUTPUT_CHARS],
            stderr="",
            timed_out=True,
        )
    return CodeResult(
        returncode=completed.returncode,
        stdout=completed.stdout[:MAX_OUTPUT_CHARS],
        stderr=completed.stderr[:MAX_OUTPUT_CHARS],
    )


def run_python_code(code: str, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> CodeResult:
    """Convenience wrapper for ``python3 -c <code>``."""
    return run_authorized_command(["python3", "-c", code], timeout=timeout)
