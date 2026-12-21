"""DB-backed sliding-window rate limiter: survives restarts and works across processes."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from della.core.errors import RateLimited
from della.models import RateLimitEvent


def count_recent(session: Session, bucket: str, now: datetime, window_seconds: int) -> int:
    since = now - timedelta(seconds=window_seconds)
    return int(
        session.scalar(
            select(func.count())
            .select_from(RateLimitEvent)
            .where(RateLimitEvent.bucket == bucket, RateLimitEvent.occurred_at > since)
        )
        or 0
    )


def check(session: Session, bucket: str, now: datetime, *, limit: int, window_seconds: int) -> None:
    if count_recent(session, bucket, now, window_seconds) >= limit:
        raise RateLimited(
            "Too many attempts. Wait before trying again.",
            details={"retry_after_seconds": window_seconds},
        )


def hit(session: Session, bucket: str, now: datetime) -> None:
    session.add(RateLimitEvent(bucket=bucket, occurred_at=now))


def prune(session: Session, now: datetime, older_than_seconds: int = 86400) -> int:
    res = session.execute(
        delete(RateLimitEvent).where(
            RateLimitEvent.occurred_at < now - timedelta(seconds=older_than_seconds)
        )
    )
    return int(getattr(res, "rowcount", 0) or 0)
