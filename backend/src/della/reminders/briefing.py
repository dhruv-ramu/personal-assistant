"""Deterministic daily briefing over tasks actually stored in Della. No AI, no invented events.

Ranking (documented, test-fixed):
  needs_attention: overdue tasks first, then unacknowledged fired reminders; within each group by
                   effective deadline instant, then priority (high first), then UUID.
  due_today / next_7_days: by effective deadline instant, priority desc, UUID.
Effective deadline instant: timed -> due_at; date-only -> end of that date in its own zone."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from della.config import Settings
from della.domain.dates import effective_zone, is_overdue, local_time_on, local_today, zone
from della.domain.domains import DomainScope
from della.domain.tasks import due_of, serialize
from della.integrations.registry import integration_statuses
from della.models import ReminderInstance, Task
from della.reminders.schedule import notification_status
from della.reminders.service import OPEN_STATES, reminder_json

ATTENTION_WINDOW = timedelta(hours=48)


def _effective_instant(task: Task, home_tz: str) -> datetime | None:
    due = due_of(task)
    if due.kind == "datetime":
        return due.at
    if due.kind == "date":
        assert due.on is not None
        return local_time_on(due.on, time(23, 59, 59), effective_zone(due, home_tz))
    return None


def _key(task: Task, home_tz: str) -> tuple[int, str, int, str]:
    inst = _effective_instant(task, home_tz)
    return (0 if inst else 1, inst.isoformat() if inst else "", -task.priority, str(task.id))


def _local_due_date(task: Task, home_tz: str) -> date | None:
    """The calendar date a deadline falls on, for bucketing into 'today'/'this week'."""
    due = due_of(task)
    if due.kind == "date":
        return due.on
    if due.kind == "datetime":
        assert due.at is not None
        return local_today(due.at, home_tz)
    return None


def build_briefing(
    session: Session,
    *,
    owner_id: uuid.UUID,
    device_id: uuid.UUID,
    scope: DomainScope,
    now: datetime,
    home_tz: str,
    day: date | None,
    settings: Settings,
) -> dict[str, Any]:
    today = local_today(now, home_tz)
    day = day or today
    tasks = list(
        session.scalars(
            select(Task).where(
                Task.owner_id == owner_id,
                Task.domain_id.in_(scope.ids),
                Task.deleted_at.is_(None),
                Task.state.in_(tuple(OPEN_STATES)),
            )
        )
    )

    def ser(t: Task) -> dict[str, Any]:
        return serialize(t, scope, now, home_tz)

    overdue = sorted(
        (t for t in tasks if is_overdue(due_of(t), now, home_tz, open_task=True)),
        key=lambda t: _key(t, home_tz),
    )
    overdue_ids = {t.id for t in overdue}
    due_today = sorted(
        (t for t in tasks if t.id not in overdue_ids and _local_due_date(t, home_tz) == day),
        key=lambda t: _key(t, home_tz),
    )
    week_end = day + timedelta(days=7)
    next_week = sorted(
        (
            t
            for t in tasks
            if t.id not in overdue_ids
            and (d := _local_due_date(t, home_tz)) is not None
            and day < d <= week_end
        ),
        key=lambda t: _key(t, home_tz),
    )
    waiting = sorted(
        (t for t in tasks if t.state in ("waiting", "blocked")), key=lambda t: _key(t, home_tz)
    )
    by_id = {t.id: t for t in tasks}
    fired = list(
        session.scalars(
            select(ReminderInstance)
            .where(
                ReminderInstance.owner_id == owner_id,
                ReminderInstance.state == "fired",
                ReminderInstance.fire_at >= now - ATTENTION_WINDOW,
                ReminderInstance.fire_at <= now,
            )
            .order_by(ReminderInstance.fire_at, ReminderInstance.id)
        )
    )
    unacked = [r for r in fired if r.task_id in by_id]
    unacked.sort(key=lambda r: (_key(by_id[r.task_id], home_tz), r.fire_at.isoformat()))

    attention: list[dict[str, Any]] = [
        {"type": "overdue_task", "task": ser(t)} for t in overdue
    ] + [
        {
            "type": "unacknowledged_reminder",
            # "Not acknowledged" is the only claim we can make; never "ignored".
            "label": "Not acknowledged",
            "reminder": reminder_json(r),
            "task": ser(by_id[r.task_id]),
        }
        for r in unacked
    ]
    last_change = max((t.updated_at for t in tasks), default=None)
    # Data sources only (APNs is a channel, not a source). Nothing is connected until real OAuth.
    from della.integrations import google_calendar as gc

    cal_status = gc.status(session, settings, owner_id, now)
    sources = {
        i["provider"]: "connected" if i["connected"] else "not_connected"
        for i in integration_statuses(settings, {gc.PROVIDER: cal_status})
        if i["provider"] != "apns"
    }
    events: list[dict[str, Any]] = []
    if cal_status["connected"]:
        tz = zone(home_tz)
        start = datetime.combine(day, time(0, 0), tz)
        end = start + timedelta(days=1)
        for e in gc.events_between(session, owner_id, scope, start, end, day, day):
            events.append(
                {
                    "id": str(e.id),
                    "summary": e.summary or "(no title)",
                    "location": e.location,
                    "start_at": e.start_at.isoformat() if e.start_at else None,
                    "end_at": e.end_at.isoformat() if e.end_at else None,
                    "all_day_date": e.start_date.isoformat() if e.start_date else None,
                    "source": gc.PROVIDER,
                }
            )
    return {
        "date": day.isoformat(),
        "timezone": home_tz,
        "generated_at": now.isoformat().replace("+00:00", "Z"),
        "is_today": day == today,
        "counts": {
            "overdue": len(overdue),
            "due_today": len(due_today),
            "next_7_days": len(next_week),
            "unacknowledged_reminders": len(unacked),
            "waiting_or_blocked": len(waiting),
            "open_without_due": sum(1 for t in tasks if t.due_kind == "none"),
        },
        "needs_attention": attention,
        "due_today": [ser(t) for t in due_today],
        "next_7_days": [ser(t) for t in next_week],
        "waiting": [ser(t) for t in waiting],
        "sources": {"della_tasks": "included", **sources},
        "coverage_note": "Tasks saved in Della and your connected Google Calendar are included."
        if cal_status["connected"]
        else "Only tasks saved in Della are included.",
        # Present only with connector evidence; includes freshness so stale data is visible.
        "calendar": {
            "status": cal_status["status"],
            "events": events,
            "last_successful_sync_at": cal_status["last_successful_sync_at"],
        },
        "last_task_change_at": last_change.isoformat() if last_change else None,
        "notifications": notification_status(
            session, device_id=device_id, owner_id=owner_id, now=now, settings=settings
        ),
    }
