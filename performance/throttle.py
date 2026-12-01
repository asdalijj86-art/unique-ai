"""Background-work throttle (v3 §22, T-9).

Enforces the background policy from :mod:`performance.profiles` in
one process: a concurrency cap per profile, and deferral (never a
silent drop) of the heavy kinds on a low profile. Every decision is
recorded in a bounded in-memory log so a T-9 session can show exactly
which background job ran, which was deferred, and why.

Kinds: ``"background-ocr"``, ``"sync"``, ``"prefetch"``,
``"tile-prefetch"``, ``"general"``. The non-essential kinds
(``background-ocr``, ``tile-prefetch``, ``provider-prefetch``) are the
ones a low profile stops; ``sync`` and ``general`` are never deferred
for being non-essential — they are only capped by concurrency.

Caller (Phase 12): :func:`background_jobs.queue.run_job` consults
this gate before every background-job run, with kind
``"background-ocr"`` for ``library_ocr_fill`` jobs and ``"general"``
for the rest. A deferral leaves the job queued in the persistent
``background_jobs`` table with a decision-log entry — deferral to
completion is real, not just a policy.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field

NON_ESSENTIAL_KINDS = ("background-ocr", "tile-prefetch", "provider-prefetch")

_MAX_LOG = 200


@dataclass
class ThrottleDecision:
    kind: str
    decision: str  # "allowed" | "deferred" | "denied-concurrency"
    reason: str
    at: float = field(default_factory=time.time)


class BackgroundThrottle:
    """In-process gate for background work."""

    def __init__(self, policy: dict | None = None):
        self._lock = threading.Lock()
        self._running: dict[str, int] = {}
        self._log: deque[ThrottleDecision] = deque(maxlen=_MAX_LOG)
        self.set_policy(policy or {"max_concurrent_background_tasks": 3,
                                   "background_ocr": "allowed",
                                   "non_essential_stopped": []})

    def set_policy(self, policy: dict) -> None:
        with self._lock:
            self._policy = dict(policy)

    @property
    def policy(self) -> dict:
        with self._lock:
            return dict(self._policy)

    def _record(self, kind: str, decision: str, reason: str) -> None:
        self._log.append(ThrottleDecision(kind=kind, decision=decision, reason=reason))

    def try_acquire(self, kind: str) -> tuple[bool, str]:
        """Ask to start background work of ``kind``.

        Returns ``(True, reason)`` when it may run (the caller MUST
        call :meth:`release` afterwards) or ``(False, reason)`` when
        it is deferred/denied — the caller must queue it, never run
        it anyway and never drop it silently.
        """
        with self._lock:
            stopped = self._policy.get("non_essential_stopped") or []
            if kind in stopped:
                reason = f"{kind} stopped on this profile (non-essential work halted)"
                self._record(kind, "deferred", reason)
                return False, reason
            if kind == "background-ocr" and self._policy.get("background_ocr") == "deferred":
                reason = ("background OCR deferred on low profile — caller must queue it "
                          "(caller: background_jobs.queue.run_job, kind library_ocr_fill)")
                self._record(kind, "deferred", reason)
                return False, reason
            running = sum(self._running.values())
            cap = int(self._policy.get("max_concurrent_background_tasks", 3))
            if running >= cap:
                reason = f"concurrency cap reached ({running}/{cap} background jobs running)"
                self._record(kind, "denied-concurrency", reason)
                return False, reason
            self._running[kind] = self._running.get(kind, 0) + 1
            self._record(kind, "allowed", f"started ({running + 1}/{cap} running)")
            return True, f"started ({running + 1}/{cap} running)"

    def release(self, kind: str) -> None:
        with self._lock:
            if self._running.get(kind, 0) > 0:
                self._running[kind] -= 1
                if self._running[kind] == 0:
                    del self._running[kind]

    @contextmanager
    def run(self, kind: str):
        """Context manager: acquire, yield True/False, release on exit.

        Yields ``False`` when the work was deferred — the body must
        skip the work (and queue it) in that case.
        """
        allowed, _reason = self.try_acquire(kind)
        try:
            yield allowed
        finally:
            if allowed:
                self.release(kind)

    def running(self) -> dict[str, int]:
        with self._lock:
            return dict(self._running)

    def decisions(self, limit: int = 50) -> list[dict]:
        with self._lock:
            entries = list(self._log)[-limit:]
        return [
            {"kind": d.kind, "decision": d.decision, "reason": d.reason, "at": d.at}
            for d in entries
        ]
