"""Daily plan: an owner-confirmed shortlist of existing tasks for one local day.

Suggestions are deterministic (same ranking as the briefing); nothing is planned, scheduled or
completed unless the owner confirms it. A plan is not a calendar appointment."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from della.core.errors import Conflict, ValidationFailed
from della.domain.dates import is_overdue, local_today
from della.domain.domains import DomainScope
from della.domain.tasks import due_of, serialize
from della.models import DailyPlan, Task
from della.reminders.briefing import _key, _local_due_date
from della.reminders.service import OPEN_STATES

MAX_SUGGESTIONS = 5
MAX_PLAN = 10


def _open_tasks(session: Session, owner_id: uuid.UUID, scope: DomainScope) -> list[Task]:
    return list(
        session.scalars(
            select(Task).where(
                Task.owner_id == owner_id,
                Task.domain_id.in_(scope.ids),
                Task.deleted_at.is_(None),
                Task.state.in_(tuple(OPEN_STATES)),
            )
        )
    )


def suggestions(tasks: list[Task], now: datetime, home_tz: str, day: date) -> list[Task]:
    """Overdue, then due on `day`, then high priority due within a week (briefing ranking)."""
    week_end = day + timedelta(days=7)
    picked: list[Task] = []
    overdue = sorted(
        (t for t in tasks if is_overdue(due_of(t), now, home_tz, open_task=True)),
        key=lambda t: _key(t, home_tz),
    )
    today = sorted(
        (t for t in tasks if t not in overdue and _local_due_date(t, home_tz) == day),
        key=lambda t: _key(t, home_tz),
    )
    soon_high = sorted(
        (
            t
            for t in tasks
            if t not in overdue
            and t not in today
            and t.priority >= 3
            and (d := _local_due_date(t, home_tz)) is not None
            and day < d <= week_end
        ),
        key=lambda t: _key(t, home_tz),
    )
    for t in overdue + today + soon_high:
        if t.state in ("waiting", "blocked"):
            continue
        picked.append(t)
        if len(picked) >= MAX_SUGGESTIONS:
            break
    return picked


def plan_json(
    plan: DailyPlan | None, by_id: dict[str, Task], scope: DomainScope, now: datetime, home_tz: str
) -> dict[str, Any] | None:
    if plan is None:
        return None
    visible = [by_id[i] for i in plan.task_ids if i in by_id]
    return {
        "date": plan.plan_date.isoformat(),
        "task_ids": [str(t.id) for t in visible],
        "tasks": [serialize(t, scope, now, home_tz) for t in visible],
        "note": plan.note,
        "confirmed_at": plan.confirmed_at.isoformat(),
        "reviewed_at": plan.reviewed_at.isoformat() if plan.reviewed_at else None,
        "version": plan.version,
    }


def get_plan(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    now: datetime,
    home_tz: str,
    day: date | None,
) -> dict[str, Any]:
    day = day or local_today(now, home_tz)
    open_tasks = _open_tasks(session, owner_id, scope)
    plan = session.scalar(
        select(DailyPlan).where(DailyPlan.owner_id == owner_id, DailyPlan.plan_date == day)
    )
    all_ids = [uuid.UUID(i) for i in (plan.task_ids if plan else [])]
    in_scope = (
        {
            str(t.id): t
            for t in session.scalars(
                select(Task).where(
                    Task.id.in_(all_ids),
                    Task.owner_id == owner_id,
                    Task.domain_id.in_(scope.ids),
                    Task.deleted_at.is_(None),
                )
            )
        }
        if all_ids
        else {}
    )
    return {
        "date": day.isoformat(),
        "plan": plan_json(plan, in_scope, scope, now, home_tz),
        "suggested": [
            serialize(t, scope, now, home_tz) for t in suggestions(open_tasks, now, home_tz, day)
        ],
        "note": "Suggestions come only from tasks saved in Della. "
        "Nothing changes until you confirm.",
    }


def save_plan(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    now: datetime,
    home_tz: str,
    day: date,
    task_ids: list[uuid.UUID],
    note: str | None,
    expected_version: int | None,
) -> dict[str, Any]:
    if len(set(task_ids)) > MAX_PLAN:
        raise ValidationFailed(f"A plan holds at most {MAX_PLAN} tasks.", code="plan_too_long")
    today = local_today(now, home_tz)
    if not today - timedelta(days=1) <= day <= today + timedelta(days=7):
        raise ValidationFailed(
            "Plans can be made for yesterday through next week.", code="invalid_plan_date"
        )
    found = set(
        session.scalars(
            select(Task.id).where(
                Task.id.in_(task_ids),
                Task.owner_id == owner_id,
                Task.domain_id.in_(scope.ids),
                Task.deleted_at.is_(None),
            )
        )
    )
    if found != set(task_ids):
        raise ValidationFailed("Some tasks are not available.", code="unknown_task")
    ordered = list(dict.fromkeys(str(t) for t in task_ids))
    plan = session.scalar(
        select(DailyPlan)
        .where(DailyPlan.owner_id == owner_id, DailyPlan.plan_date == day)
        .with_for_update()
    )
    if plan is None:
        plan = DailyPlan(
            owner_id=owner_id,
            plan_date=day,
            task_ids=ordered,
            note=note,
            confirmed_at=now,
            version=1,
        )
        session.add(plan)
    else:
        if expected_version is not None and plan.version != expected_version:
            raise Conflict("This plan changed on another device.", code="version_conflict")
        plan.task_ids, plan.note, plan.confirmed_at = ordered, note, now
        plan.version += 1
    session.flush()
    return get_plan(session, owner_id=owner_id, scope=scope, now=now, home_tz=home_tz, day=day)


def mark_reviewed(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    now: datetime,
    home_tz: str,
    day: date,
) -> dict[str, Any]:
    plan = session.scalar(
        select(DailyPlan)
        .where(DailyPlan.owner_id == owner_id, DailyPlan.plan_date == day)
        .with_for_update()
    )
    if plan is None:
        raise ValidationFailed("There is no plan for that day.", code="no_plan")
    plan.reviewed_at = now
    session.flush()
    return get_plan(session, owner_id=owner_id, scope=scope, now=now, home_tz=home_tz, day=day)
