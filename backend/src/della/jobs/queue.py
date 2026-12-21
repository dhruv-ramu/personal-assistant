"""Durable Postgres job queue.

* enqueue: inserted inside the caller's transaction (transactional outbox); duplicate
  idempotency keys are ignored, so retries never create a second job.
* lease:   short transaction, `FOR UPDATE SKIP LOCKED`; attempts are counted at lease time so a
  crash mid-execution still consumes an attempt (bounded retries even under repeated crashes).
* finish:  fenced by (job id, locked_by, state='leased'): a worker whose lease was reclaimed
  cannot overwrite the new owner's result.
* reclaim: expired leases go back to `retry` or to `dead` when attempts are exhausted.
External calls must happen *between* lease and finish, never inside a DB transaction."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from della.audit.redaction import redact
from della.core.trace import get_trace_id
from della.models import DeadLetter, Job

BACKOFF_BASE_SECONDS = 10
BACKOFF_CAP_SECONDS = 3600


@dataclass(frozen=True)
class LeasedJob:
    id: uuid.UUID
    kind: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    trace_id: str | None
    lease_expires_at: datetime


def enqueue(
    session: Session,
    *,
    kind: str,
    payload: dict[str, Any],
    run_at: datetime,
    idempotency_key: str,
    now: datetime,
    max_attempts: int = 5,
    priority: int = 0,
) -> Job | None:
    stmt = (
        insert(Job)
        .values(
            id=uuid.uuid4(),
            kind=kind,
            payload_json=payload,
            run_at=run_at,
            state="pending",
            priority=priority,
            attempts=0,
            max_attempts=max_attempts,
            idempotency_key=idempotency_key,
            trace_id=get_trace_id(),
            created_at=now,
        )
        .on_conflict_do_nothing(index_elements=["idempotency_key"])
        .returning(Job.id)
    )
    new_id = session.execute(stmt).scalar_one_or_none()
    if new_id is None:
        return session.scalar(select(Job).where(Job.idempotency_key == idempotency_key))
    return session.get(Job, new_id)


def backoff_seconds(job_id: uuid.UUID, attempts: int) -> int:
    base: int = min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** max(0, attempts - 1))
    # Deterministic jitter (0-25%) so tests are reproducible and retries don't stampede.
    jitter_pct = int(hashlib.sha256(f"{job_id}:{attempts}".encode()).hexdigest()[:4], 16) % 26
    return base + base * jitter_pct // 100


_LEASE_SQL = text("""
UPDATE jobs SET state = 'leased', locked_by = :worker, lease_expires_at = :lease_until,
       attempts = attempts + 1
WHERE id IN (
    SELECT id FROM jobs
    WHERE state IN ('pending', 'retry') AND run_at <= :now
      AND (CAST(:include AS text[]) IS NULL OR kind = ANY(CAST(:include AS text[])))
      AND (CAST(:exclude AS text[]) IS NULL OR NOT (kind = ANY(CAST(:exclude AS text[]))))
    ORDER BY priority DESC, run_at, created_at
    LIMIT :limit
    FOR UPDATE SKIP LOCKED
)
RETURNING id, kind, payload_json, attempts, max_attempts, trace_id, lease_expires_at
""")


def lease(
    session: Session,
    *,
    worker_id: str,
    now: datetime,
    lease_seconds: int,
    limit: int = 1,
    include_kinds: tuple[str, ...] | None = None,
    exclude_kinds: tuple[str, ...] | None = None,
) -> list[LeasedJob]:
    rows = session.execute(
        _LEASE_SQL,
        {
            "worker": worker_id,
            "now": now,
            "limit": limit,
            "lease_until": now + timedelta(seconds=lease_seconds),
            "include": list(include_kinds) if include_kinds else None,
            "exclude": list(exclude_kinds) if exclude_kinds else None,
        },
    ).all()
    return [
        LeasedJob(
            r.id, r.kind, r.payload_json, r.attempts, r.max_attempts, r.trace_id, r.lease_expires_at
        )
        for r in rows
    ]


def _owned(session: Session, job_id: uuid.UUID, worker_id: str) -> Job | None:
    return session.scalar(
        select(Job)
        .where(Job.id == job_id, Job.locked_by == worker_id, Job.state == "leased")
        .with_for_update()
    )


def succeed(session: Session, job_id: uuid.UUID, worker_id: str, now: datetime) -> bool:
    job = _owned(session, job_id, worker_id)
    if job is None:
        return False
    job.state, job.completed_at, job.locked_by, job.lease_expires_at = "succeeded", now, None, None
    return True


def _dead(session: Session, job: Job, now: datetime, error_class: str, action: str) -> None:
    job.state, job.completed_at, job.locked_by, job.lease_expires_at = "dead", now, None, None
    session.add(
        DeadLetter(
            original_job_id=job.id,
            kind=job.kind,
            error_class=error_class,
            payload_redacted=redact(job.payload_json),
            failed_at=now,
            action_needed=action,
        )
    )


def fail(
    session: Session,
    job_id: uuid.UUID,
    worker_id: str,
    now: datetime,
    *,
    error_class: str,
    message: str,
    retryable: bool,
) -> str | None:
    job = _owned(session, job_id, worker_id)
    if job is None:
        return None
    job.last_error = f"{error_class}: {message}"[:500]
    if not retryable or job.attempts >= job.max_attempts:
        _dead(
            session,
            job,
            now,
            error_class,
            "inspect and requeue" if retryable else "terminal error; fix cause before requeue",
        )
        return "dead"
    job.state, job.locked_by, job.lease_expires_at = "retry", None, None
    job.run_at = now + timedelta(seconds=backoff_seconds(job.id, job.attempts))
    return "retry"


def extend_lease(
    session: Session, job_id: uuid.UUID, worker_id: str, now: datetime, lease_seconds: int
) -> bool:
    job = _owned(session, job_id, worker_id)
    if job is None:
        return False
    job.lease_expires_at = now + timedelta(seconds=lease_seconds)
    return True


def reclaim_expired(session: Session, now: datetime) -> dict[str, int]:
    stale = session.scalars(
        select(Job)
        .where(Job.state == "leased", Job.lease_expires_at < now)
        .with_for_update(skip_locked=True)
    ).all()
    out = {"retry": 0, "dead": 0}
    for job in stale:
        job.last_error = "lease_expired: worker did not finish before lease expiry"
        if job.attempts >= job.max_attempts:
            _dead(session, job, now, "LeaseExpired", "worker repeatedly crashed or hung")
            out["dead"] += 1
        else:
            job.state, job.locked_by, job.lease_expires_at = "retry", None, None
            job.run_at = now
            out["retry"] += 1
    return out


def counts(session: Session) -> dict[str, int]:
    rows = session.execute(select(Job.state, func.count()).group_by(Job.state)).all()
    result = {s: 0 for s in ("pending", "leased", "retry", "succeeded", "dead", "cancelled")}
    result.update({state: int(n) for state, n in rows})
    return result


def overdue_ready(session: Session, now: datetime, grace_seconds: int = 60) -> int:
    """Jobs that should have started more than `grace_seconds` ago but have not."""
    return int(
        session.scalar(
            select(func.count())
            .select_from(Job)
            .where(
                Job.state.in_(("pending", "retry")),
                Job.run_at < now - timedelta(seconds=grace_seconds),
            )
        )
        or 0
    )


def oldest_ready_age_seconds(session: Session, now: datetime) -> float | None:
    """Age of the oldest job that is due to run but not yet leased (queue lag)."""
    oldest = session.scalar(
        select(func.min(Job.run_at)).where(Job.state.in_(("pending", "retry")), Job.run_at <= now)
    )
    return None if oldest is None else round((now - oldest).total_seconds(), 1)


def expired_leases(session: Session, now: datetime) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.state == "leased", Job.lease_expires_at < now)
        )
        or 0
    )
