"""Persistent background-jobs queue (Master Plan 2 v3, Phase 12, T-29).

The v3 home for recurring tasks and the offline task queue
(traceability matrix P1-9b/P1-9c — MISSING until this phase). Jobs
live in the ``background_jobs`` table (SQLite local / PostgreSQL
cloud, migration v4), so the queue survives a restart; every runner
decision is recorded in ``background_job_events``.

The runner consults the Phase 11 :class:`performance.throttle.
BackgroundThrottle` gate before every run — this package is the
gate's first real production caller. A deferral is never a silent
drop: the job stays ``queued`` with a decision-log entry naming the
reason, and the next run attempt picks it up again.
"""

from __future__ import annotations

from background_jobs.queue import (
    JobDecision,
    JobResult,
    claim_next,
    complete_job,
    defer_job,
    enqueue_job,
    fail_job,
    get_job,
    job_to_dict,
    list_jobs,
    run_due_jobs,
    run_job,
)

__all__ = [
    "JobDecision",
    "JobResult",
    "claim_next",
    "complete_job",
    "defer_job",
    "enqueue_job",
    "fail_job",
    "get_job",
    "job_to_dict",
    "list_jobs",
    "run_due_jobs",
    "run_job",
]
