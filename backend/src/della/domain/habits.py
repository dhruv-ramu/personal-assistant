"""Habits: a repeating task marked `is_habit`. The series already holds one row per occurrence
(only the next one is materialized, on completion), so streaks are derived, never stored:

- an occurrence counts when it was completed on or before its own local date;
- the streak is the trailing run of counted occurrences, and drops to 0 once the open occurrence's
  date has passed without completion (a missed day);
- `best` is the longest run ever.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from della.domain import tasks as task_svc
from della.domain.dates import local_today, zone
from della.domain.domains import DomainScope
from della.models import Task
from della.reminders.service import OPEN_STATES


def _on_time(t: Task, tz: str) -> bool:
    if t.completed_at is None or t.occurrence_on is None:
        return False
    return t.completed_at.astimezone(zone(tz)).date() <= t.occurrence_on


def summarize(series: list[Task], now: datetime, tz: str) -> dict[str, Any] | None:
    series = sorted(series, key=lambda t: t.occurrence_index or 0)
    open_ = [t for t in series if t.state in OPEN_STATES]
    if not open_:
        return None  # series finished
    current = open_[-1]
    done = [t for t in series if t.state == "completed"]
    today = local_today(now, tz)
    best = run = 0
    for t in done:
        run = run + 1 if _on_time(t, tz) else 0
        best = max(best, run)
    streak = run
    if current.occurrence_on is not None and current.occurrence_on < today:
        streak = 0  # the open occurrence was missed
    done_today = any(
        t.completed_at is not None and t.completed_at.astimezone(zone(tz)).date() == today
        for t in done
    )
    return {
        "current": current,
        "streak": streak,
        "best": best,
        "done_today": done_today,
        "completed_total": len(done),
    }


def list_habits(
    session: Session, *, owner_id: uuid.UUID, scope: DomainScope, now: datetime, home_tz: str
) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(Task).where(
            Task.owner_id == owner_id,
            Task.domain_id.in_(scope.ids),
            Task.deleted_at.is_(None),
            Task.is_habit.is_(True),
            Task.series_id.is_not(None),
        )
    ).all()
    by_series: dict[uuid.UUID, list[Task]] = {}
    for t in rows:
        assert t.series_id is not None
        by_series.setdefault(t.series_id, []).append(t)
    out = []
    for sid, items in by_series.items():
        s = summarize(items, now, home_tz)
        if s is None:
            continue
        cur: Task = s.pop("current")
        out.append(
            {
                "series_id": str(sid),
                "task": task_svc.serialize(cur, scope, now, home_tz),
                **s,
            }
        )
    return sorted(out, key=lambda h: (h["done_today"], h["task"]["title"].lower()))
