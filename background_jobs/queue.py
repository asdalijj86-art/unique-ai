"""The persistent background-jobs queue (Phase 12, T-29).

Every function takes an explicit SQLAlchemy session — the caller
owns the transaction boundary (the API endpoints pass the request
session; the tests pass a throwaway-DB session). No function here
opens its own connection, so the queue works identically on the
SQLite local database and the PostgreSQL cloud database.

Runner contract (see :func:`run_job`):

1. Only a ``queued`` job whose ``next_run_at`` has passed runs.
2. A job with ``requires_online=True`` never runs while
   ``online=False`` — it stays queued with a decision-log entry,
   and runs on reconnect.
3. The :class:`performance.throttle.BackgroundThrottle` gate is
   consulted first. When it defers, the job stays ``queued`` and the
   decision is logged — deferral is never a silent drop.
4. A handler that raises ends the job ``failed`` with the reason in
   ``last_error`` and the payload intact, so it can be re-run.
5. A recurring job (``interval_seconds`` set) that completes is
   rescheduled on the SAME row (``next_run_at = now + interval``,
   ``runs_completed`` incremented) instead of being deleted.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from database.models import BackgroundJob, BackgroundJobEvent


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_dt(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


@dataclass
class JobResult:
    """What one run attempt did — the API returns this verbatim."""

    job_id: int
    decision: str  # "ran" | "deferred" | "skipped-offline" | "failed" | "not-due" | "not-found" | "not-queued"
    reason: str
    status: str
    result: dict | None = None


# Backwards-friendly alias used by the API layer.
JobDecision = JobResult


def _log(db, job: BackgroundJob, decision: str, reason: str = "") -> None:
    db.add(BackgroundJobEvent(job_id=job.id, decision=decision, reason=reason))


def enqueue_job(
    db,
    user_id: int,
    kind: str,
    payload: dict | None = None,
    interval_seconds: int | None = None,
    run_at: datetime | None = None,
    requires_online: bool = False,
) -> BackgroundJob:
    """Enqueue one job. ``interval_seconds`` makes it recurring;
    ``run_at`` (default: now) is its first eligible time."""
    if not kind or not isinstance(kind, str):
        raise ValueError("kind must be a non-empty string")
    if interval_seconds is not None and interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive when set")
    job = BackgroundJob(
        user_id=user_id,
        kind=kind,
        payload=json.dumps(payload or {}, ensure_ascii=False),
        status="queued",
        interval_seconds=interval_seconds,
        next_run_at=run_at or _utcnow(),
        requires_online=bool(requires_online),
    )
    db.add(job)
    db.flush()
    _log(db, job, "enqueued",
         f"kind={kind}" + (f" recurring every {interval_seconds}s" if interval_seconds else "")
         + (" requires-online" if requires_online else ""))
    db.commit()
    return job


def get_job(db, job_id: int, user_id: int | None = None) -> BackgroundJob | None:
    query = db.query(BackgroundJob).filter(BackgroundJob.id == job_id)
    if user_id is not None:
        query = query.filter(BackgroundJob.user_id == user_id)
    return query.first()


def list_jobs(db, user_id: int, status: str | None = None,
              limit: int = 50, offset: int = 0) -> tuple[list[BackgroundJob], int]:
    """One page of the user's jobs (newest first) + the total count."""
    query = db.query(BackgroundJob).filter(BackgroundJob.user_id == user_id)
    if status:
        query = query.filter(BackgroundJob.status == status)
    total = query.count()
    rows = (query.order_by(BackgroundJob.id.desc())
            .offset(max(0, offset)).limit(max(1, min(limit, 200))).all())
    return rows, total


def job_to_dict(job: BackgroundJob, events: list[BackgroundJobEvent] | None = None) -> dict:
    data = {
        "id": job.id,
        "kind": job.kind,
        "payload": json.loads(job.payload or "{}"),
        "status": job.status,
        "interval_seconds": job.interval_seconds,
        "next_run_at": job.next_run_at.isoformat() if job.next_run_at else None,
        "requires_online": job.requires_online,
        "attempts": job.attempts,
        "runs_completed": job.runs_completed,
        "last_error": job.last_error,
        "last_result": json.loads(job.last_result or "{}"),
        "last_run_at": job.last_run_at.isoformat() if job.last_run_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
    }
    if events is not None:
        data["events"] = [
            {"decision": e.decision, "reason": e.reason,
             "at": e.created_at.isoformat() if e.created_at else None}
            for e in events
        ]
    return data


def claim_next(db, user_id: int | None = None, kinds: list[str] | None = None) -> BackgroundJob | None:
    """Oldest due, queued job (optionally filtered by user / kinds).

    "Due" means ``next_run_at`` is NULL or in the past. The row is
    NOT marked running here — :func:`run_job` owns the claim, so a
    throttle deferral never leaves a job stuck in ``running``.
    """
    now = _utcnow()
    query = db.query(BackgroundJob).filter(BackgroundJob.status == "queued")
    if user_id is not None:
        query = query.filter(BackgroundJob.user_id == user_id)
    if kinds:
        query = query.filter(BackgroundJob.kind.in_(kinds))
    query = query.filter(
        (BackgroundJob.next_run_at.is_(None)) | (BackgroundJob.next_run_at <= now)
    )
    return query.order_by(BackgroundJob.id.asc()).first()


def defer_job(db, job: BackgroundJob, reason: str) -> JobResult:
    """Record a throttle deferral. The job stays ``queued`` — the
    status is never flipped to a terminal state by a deferral, and
    the reason is kept both on the row and in the decision log."""
    job.status = "queued"
    job.last_error = reason
    _log(db, job, "deferred", reason)
    db.commit()
    return JobResult(job_id=job.id, decision="deferred", reason=reason, status="queued")


def complete_job(db, job: BackgroundJob, result: dict) -> JobResult:
    """Mark a run complete. A recurring job is rescheduled on the
    same row; a one-shot job ends ``done``."""
    now = _utcnow()
    job.attempts += 1
    job.runs_completed += 1
    job.last_run_at = now
    job.last_result = json.dumps(result or {}, ensure_ascii=False)
    job.last_error = ""
    if job.interval_seconds:
        job.next_run_at = now + timedelta(seconds=int(job.interval_seconds))
        job.status = "queued"
        _log(db, job, "rescheduled",
             f"recurring: next run at {job.next_run_at.isoformat()}")
        db.commit()
        return JobResult(job_id=job.id, decision="ran",
                         reason=f"completed; rescheduled for {job.next_run_at.isoformat()}",
                         status="queued", result=result)
    job.status = "done"
    _log(db, job, "completed", "run completed")
    db.commit()
    return JobResult(job_id=job.id, decision="ran", reason="completed",
                     status="done", result=result)


def fail_job(db, job: BackgroundJob, reason: str) -> JobResult:
    """Mark a run failed. The payload stays intact, so the job can be
    re-run; the reason is recorded on the row and in the log."""
    job.attempts += 1
    job.last_run_at = _utcnow()
    job.status = "failed"
    job.last_error = reason
    _log(db, job, "failed", reason)
    db.commit()
    return JobResult(job_id=job.id, decision="failed", reason=reason, status="failed")


def run_job(db, job: BackgroundJob, throttle, handlers: dict,
            online: bool = True) -> JobResult:
    """Run one job through the throttle gate (or record why it did not run).

    ``handlers`` maps kind -> ``callable(payload_dict) -> dict``.
    ``throttle`` is a :class:`performance.throttle.BackgroundThrottle`
    (or any object with ``try_acquire(kind)`` / ``release(kind)``).
    The throttle kind for a job is ``"background-ocr"`` for
    ``library_ocr_fill`` and ``"general"`` for every other kind.
    """
    if job.status != "queued":
        return JobResult(job_id=job.id, decision="not-queued",
                         reason=f"job is {job.status}, not queued", status=job.status)
    now = _utcnow()
    # SQLite returns naive datetimes for DateTime(timezone=True)
    # columns; normalise before comparing (Postgres returns aware).
    due_at = _parse_dt(job.next_run_at)
    if due_at is not None and due_at > now:
        return JobResult(job_id=job.id, decision="not-due",
                         reason=f"next run at {due_at.isoformat()}",
                         status="queued")
    if job.requires_online and not online:
        _log(db, job, "deferred", "offline: requires-online job waits for reconnect")
        db.commit()
        return JobResult(job_id=job.id, decision="skipped-offline",
                         reason="offline: requires-online job waits for reconnect",
                         status="queued")
    handler = handlers.get(job.kind)
    throttle_kind = "background-ocr" if job.kind == "library_ocr_fill" else "general"
    allowed, gate_reason = throttle.try_acquire(throttle_kind)
    if not allowed:
        return defer_job(db, job, gate_reason)
    if handler is None:
        # The gate is consulted first: a job the gate defers must
        # defer even when its kind has no handler registered, or the
        # deferral would turn into a spurious failure.
        throttle.release(throttle_kind)
        return fail_job(db, job, f"no handler registered for kind {job.kind!r}")
    job.status = "running"
    _log(db, job, "started", gate_reason)
    db.commit()
    try:
        result = handler(json.loads(job.payload or "{}"))
    except Exception as exc:  # noqa: BLE001 - a handler failure is a job failure, not a crash
        throttle.release(throttle_kind)
        return fail_job(db, job, f"{type(exc).__name__}: {exc}")
    throttle.release(throttle_kind)
    return complete_job(db, job, result if isinstance(result, dict) else {"result": result})


def run_due_jobs(db, throttle, handlers: dict, user_id: int | None = None,
                 online: bool = True, limit: int = 20) -> list[JobResult]:
    """Run every due queued job (up to ``limit``), oldest first.

    Each job is decided independently: a deferred job stays queued
    for the next run, a failed job is recorded and the loop goes on
    to the next job. Returns one :class:`JobResult` per job seen.
    """
    outcomes: list[JobResult] = []
    seen: set[int] = set()
    for _ in range(max(1, limit)):
        job = claim_next(db, user_id=user_id)
        # A deferred job stays queued and due, so without this guard
        # the loop would claim the same job again and defer it
        # ``limit`` times in one run. Each job is decided once per run.
        while job is not None and job.id in seen:
            # Find the next due job after the seen one.
            now = _utcnow()
            query = db.query(BackgroundJob).filter(
                BackgroundJob.status == "queued",
                BackgroundJob.id > job.id,
                (BackgroundJob.next_run_at.is_(None)) | (BackgroundJob.next_run_at <= now),
            )
            if user_id is not None:
                query = query.filter(BackgroundJob.user_id == user_id)
            job = query.order_by(BackgroundJob.id.asc()).first()
        if job is None:
            break
        seen.add(job.id)
        outcomes.append(run_job(db, job, throttle, handlers, online=online))
    return outcomes
