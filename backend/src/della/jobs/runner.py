"""Worker and scheduler process loops (same package, different entry points).

worker:    lease -> execute handler (no open transaction) -> record result; heartbeat each loop.
scheduler: reclaim expired leases, prune rate-limit rows, heartbeat every tick.
Both stop cleanly on SIGTERM/SIGINT."""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading
from collections.abc import Callable
from datetime import datetime
from typing import Literal

from sqlalchemy.orm import Session, sessionmaker

from della.auth import ratelimit
from della.config import Settings
from della.core.trace import new_trace_id, set_trace_id
from della.db import transaction
from della.jobs import heartbeat, queue
from della.jobs.handlers import (
    AI_KINDS,
    Handler,
    JobContext,
    RetryableError,
    TerminalError,
    get_handlers,
)

log = logging.getLogger("della.runner")


def instance_id(component: str) -> str:
    return f"{component}:{socket.gethostname()}:{os.getpid()}"


type Queue = Literal["default", "ai", "all"]


def _filters(queue_name: Queue) -> dict[str, tuple[str, ...] | None]:
    if queue_name == "ai":
        return {"include_kinds": AI_KINDS, "exclude_kinds": None}
    if queue_name == "default":
        return {"include_kinds": None, "exclude_kinds": AI_KINDS}
    return {"include_kinds": None, "exclude_kinds": None}


def run_worker_once(
    factory: sessionmaker[Session],
    settings: Settings,
    now: Callable[[], datetime],
    worker_id: str,
    *,
    batch: int = 5,
    handlers: dict[str, Handler] | None = None,
    queue_name: Queue = "all",
) -> int:
    handlers = handlers or get_handlers()
    with transaction(factory) as s:
        leased = queue.lease(
            s,
            worker_id=worker_id,
            now=now(),
            lease_seconds=settings.job_lease_seconds,
            limit=batch,
            **_filters(queue_name),
        )
    for job in leased:
        ctx = JobContext(
            factory=factory, settings=settings, now=now, job_id=job.id, worker_id=worker_id
        )
        set_trace_id(job.trace_id or new_trace_id())
        handler = handlers.get(job.kind)
        try:
            if handler is None:
                raise TerminalError(f"no handler for job kind {job.kind!r}")
            handler(ctx, job.payload)
        except (RetryableError, TerminalError, Exception) as exc:
            retryable = not isinstance(exc, TerminalError)
            with transaction(factory) as s:
                outcome = queue.fail(
                    s,
                    job.id,
                    worker_id,
                    now(),
                    error_class=type(exc).__name__,
                    message=str(exc),
                    retryable=retryable,
                )
            log.warning(
                "job failed",
                extra={
                    "job_id": str(job.id),
                    "job_kind": job.kind,
                    "attempt": job.attempts,
                    "outcome": outcome,
                    "error_class": type(exc).__name__,
                },
            )
            continue
        with transaction(factory) as s:
            owned = queue.succeed(s, job.id, worker_id, now())
        if not owned:
            log.warning(
                "job finished after lease was lost; result not recorded",
                extra={"job_id": str(job.id), "job_kind": job.kind},
            )
    with transaction(factory) as s:
        heartbeat.beat(
            s,
            "ai-worker" if queue_name == "ai" else "worker",
            worker_id,
            now(),
            {"last_batch": len(leased)},
        )
    return len(leased)


def run_scheduler_once(
    factory: sessionmaker[Session],
    now: Callable[[], datetime],
    scheduler_id: str,
    settings: Settings | None = None,
) -> dict[str, int]:
    with transaction(factory) as s:
        reclaimed = queue.reclaim_expired(s, now())
        ratelimit.prune(s, now())
        if settings is not None:
            from della.integrations import google_calendar

            google_calendar.enqueue_due_syncs(s, settings, now())
        from della.domain import proactive

        proactive.run_due(s, now())
        heartbeat.beat(s, "scheduler", scheduler_id, now(), reclaimed)
    if reclaimed["retry"] or reclaimed["dead"]:
        log.warning("reclaimed expired leases", extra=reclaimed)
    return reclaimed


def _stop_event() -> threading.Event:
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    return stop


def worker_forever(
    factory: sessionmaker[Session],
    settings: Settings,
    now: Callable[[], datetime],
    queue_name: Queue = "default",
) -> None:
    wid = instance_id("ai-worker" if queue_name == "ai" else "worker")
    stop = _stop_event()
    log.info("worker started", extra={"instance": wid})
    while not stop.is_set():
        try:
            n = run_worker_once(
                factory,
                settings,
                now,
                wid,
                queue_name=queue_name,
                batch=1 if queue_name == "ai" else 5,
            )
        except Exception:
            log.exception("worker loop error")
            n = 0
        if n == 0:
            stop.wait(settings.worker_poll_seconds)
    log.info("worker stopped")


def scheduler_forever(
    factory: sessionmaker[Session], settings: Settings, now: Callable[[], datetime]
) -> None:
    sid = instance_id("scheduler")
    stop = _stop_event()
    log.info("scheduler started", extra={"instance": sid})
    while not stop.is_set():
        try:
            run_scheduler_once(factory, now, sid, settings)
        except Exception:
            log.exception("scheduler loop error")
        stop.wait(settings.scheduler_tick_seconds)
    log.info("scheduler stopped")
