"""Reminder planning. Gate A policy: one reminder per open task with a future deadline.

* datetime due -> fires at the due instant.
* date due     -> fires at DELLA_DATE_ONLY_REMINDER_TIME local on the due date (the due date is
                  never altered; the reminder time is a separate, configurable choice).

Every change to a task's due/state cancels the previous instances and their jobs in the same
transaction, then plans new ones keyed by task version (dedupe key is unique)."""

from __future__ import annotations

import uuid
from datetime import datetime, time

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from della.domain.dates import Due, effective_zone, local_time_on
from della.jobs import queue
from della.models import Job, ReminderInstance, Task

OPEN_STATES = frozenset(
    {"captured", "clarification_needed", "planned", "active", "waiting", "blocked"}
)
REMINDER_JOB = "reminder.fire"


def parse_hhmm(value: str) -> time:
    hh, mm = value.split(":")
    return time(int(hh), int(mm))


def plan_fire_at(due: Due, home_tz: str, date_only_time: str) -> datetime | None:
    if due.kind == "datetime":
        return due.at
    if due.kind == "date":
        assert due.on is not None
        return local_time_on(due.on, parse_hhmm(date_only_time), effective_zone(due, home_tz))
    return None


def cancel_pending(
    session: Session, task_id: uuid.UUID, now: datetime, reason: str = "cancelled"
) -> int:
    rows = session.scalars(
        select(ReminderInstance)
        .where(ReminderInstance.task_id == task_id, ReminderInstance.state == "scheduled")
        .with_for_update()
    ).all()
    for r in rows:
        r.state = reason
        r.cancelled_at = now
        if r.job_id is not None:
            # Pending jobs are cancelled outright; a job already leased will see the instance
            # is no longer `scheduled` and finish as obsolete.
            session.execute(
                update(Job)
                .where(Job.id == r.job_id, Job.state.in_(("pending", "retry")))
                .values(state="cancelled", completed_at=now)
            )
    return len(rows)


def reconcile(
    session: Session, task: Task, due: Due, home_tz: str, now: datetime, date_only_time: str
) -> ReminderInstance | None:
    cancel_pending(session, task.id, now, reason="cancelled")
    if task.state not in OPEN_STATES:
        return None
    fire_at = plan_fire_at(due, home_tz, date_only_time)
    if fire_at is None or fire_at <= now:
        return None
    dedupe = f"task:{task.id}:v{task.version}:{fire_at.isoformat()}:0"
    inst = ReminderInstance(
        owner_id=task.owner_id,
        task_id=task.id,
        task_version=task.version,
        kind="due",
        fire_at=fire_at,
        dedupe_key=dedupe,
        created_at=now,
    )
    session.add(inst)
    session.flush()
    job = queue.enqueue(
        session,
        kind=REMINDER_JOB,
        payload={"reminder_instance_id": str(inst.id)},
        run_at=fire_at,
        idempotency_key=f"reminder:{inst.id}",
        now=now,
        priority=5,
    )
    inst.job_id = job.id if job else None
    return inst
