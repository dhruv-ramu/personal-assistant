"""Canonical task ledger. All reads/writes are owner- and domain-scoped."""

from __future__ import annotations

import base64
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any, Literal

from sqlalchemy import Select, and_, or_, select
from sqlalchemy.orm import Session

from della.audit import log as audit
from della.core.errors import Conflict, NotFound, ValidationFailed
from della.domain.dates import NO_DUE, Due, is_overdue, local_time_on, local_today, zone
from della.domain.domains import DomainScope
from della.domain.reminders import OPEN_STATES, cancel_pending, reconcile
from della.models import ReminderInstance, Task, TaskEvent

SETTABLE_STATES = frozenset(OPEN_STATES)
View = Literal["today", "upcoming", "all", "open", "completed"]


@dataclass(frozen=True)
class Actor:
    kind: str  # "device" | "assistant_tool" | "admin_cli" | "system"
    id: str | None
    owner_id: uuid.UUID
    home_timezone: str


def due_of(task: Task) -> Due:
    if task.due_kind == "datetime":
        return Due("datetime", at=task.due_at, timezone=task.due_timezone)
    if task.due_kind == "date":
        return Due("date", on=task.due_date, timezone=task.due_timezone)
    return NO_DUE


def _apply_due(task: Task, due: Due) -> None:
    task.due_kind, task.due_at, task.due_date, task.due_timezone = (
        due.kind,
        due.at,
        due.on,
        due.timezone,
    )


def due_json(due: Due) -> dict[str, Any]:
    return {
        "kind": due.kind,
        "at": due.at.isoformat().replace("+00:00", "Z") if due.at else None,
        "on": due.on.isoformat() if due.on else None,
        "timezone": due.timezone,
        "floating": due.floating,
    }


def serialize(task: Task, scope: DomainScope, now: datetime, home_tz: str) -> dict[str, Any]:
    due = due_of(task)
    return {
        "id": str(task.id),
        "title": task.title,
        "detail": task.detail,
        "state": task.state,
        "priority": task.priority,
        "domain": scope.slug_for(task.domain_id),
        "due": due_json(due),
        "is_overdue": is_overdue(due, now, home_tz, open_task=task.state in OPEN_STATES),
        "version": task.version,
        "source": {"kind": task.source_kind, "ref": task.source_ref},
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
        "created_at": task.created_at.isoformat(),
        "updated_at": task.updated_at.isoformat(),
    }


def _event(
    session: Session,
    task: Task,
    actor: Actor,
    now: datetime,
    event_type: str,
    previous_state: str | None,
    change: dict[str, Any],
) -> None:
    session.add(
        TaskEvent(
            task_id=task.id,
            event_type=event_type,
            previous_state=previous_state,
            new_state=task.state,
            task_version=task.version,
            change_json=change,
            actor_kind=actor.kind,
            actor_id=actor.id,
            occurred_at=now,
        )
    )


def create_task(
    session: Session,
    *,
    actor: Actor,
    scope: DomainScope,
    now: datetime,
    title: str,
    detail: str | None,
    priority: int,
    due: Due,
    domain: str,
    source_kind: str,
    source_ref: str | None = None,
    source_event_id: uuid.UUID | None = None,
    state: str = "planned",
    date_only_time: str,
) -> Task:
    title = title.strip()
    if not title:
        raise ValidationFailed("Title must not be empty.", code="title_required")
    if state not in SETTABLE_STATES:
        raise ValidationFailed("New tasks must start in an open state.", code="invalid_state")
    task = Task(
        id=uuid.uuid4(),
        owner_id=actor.owner_id,
        domain_id=scope.require(domain),
        title=title,
        detail=detail,
        priority=priority,
        state=state,
        source_kind=source_kind,
        source_ref=source_ref,
        source_event_id=source_event_id,
        version=1,
        created_at=now,
        updated_at=now,
    )
    _apply_due(task, due)
    session.add(task)
    session.flush()
    _event(session, task, actor, now, "created", None, {"due": due_json(due), "priority": priority})
    reconcile(session, task, due, actor.home_timezone, now, date_only_time)
    audit.record(
        session,
        now=now,
        action="task.create",
        result_code="ok",
        owner_id=actor.owner_id,
        actor_kind=actor.kind,
        actor_id=actor.id,
        object_kind="task",
        object_id=task.id,
        metadata={"domain": domain, "source_kind": source_kind},
    )
    return task


def _scoped(scope: DomainScope, owner_id: uuid.UUID) -> Select[Any]:
    return select(Task).where(
        Task.owner_id == owner_id, Task.domain_id.in_(scope.ids), Task.deleted_at.is_(None)
    )


def get_task(
    session: Session,
    owner_id: uuid.UUID,
    scope: DomainScope,
    task_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> Task:
    stmt = _scoped(scope, owner_id).where(Task.id == task_id)
    if for_update:
        stmt = stmt.with_for_update()
    task: Task | None = session.scalar(stmt)
    if task is None:
        # Same response for "doesn't exist" and "not in your domains": no existence oracle.
        raise NotFound("Task not found.")
    return task


def _check_version(
    task: Task, expected: int, scope: DomainScope, now: datetime, home_tz: str
) -> None:
    if task.version != expected:
        raise Conflict(
            "This task changed since you loaded it.",
            code="version_conflict",
            details={"current": serialize(task, scope, now, home_tz)},
        )


def update_task(
    session: Session,
    *,
    actor: Actor,
    scope: DomainScope,
    now: datetime,
    task_id: uuid.UUID,
    expected_version: int,
    changes: dict[str, Any],
    date_only_time: str,
) -> Task:
    task = get_task(session, actor.owner_id, scope, task_id, for_update=True)
    _check_version(task, expected_version, scope, now, actor.home_timezone)
    if task.state in ("completed", "cancelled") and set(changes) - {"title", "detail"}:
        raise Conflict("Reopen the task before changing its schedule or state.", code="task_closed")
    before = task.state
    diff: dict[str, Any] = {}
    if "title" in changes:
        title = str(changes["title"]).strip()
        if not title:
            raise ValidationFailed("Title must not be empty.", code="title_required")
        diff["title"] = True
        task.title = title
    if "detail" in changes:
        diff["detail"] = True
        task.detail = changes["detail"]
    if "priority" in changes:
        diff["priority"] = [task.priority, changes["priority"]]
        task.priority = changes["priority"]
    if "domain" in changes:
        task.domain_id = scope.require(changes["domain"])
        diff["domain"] = changes["domain"]
    if "state" in changes:
        if changes["state"] not in SETTABLE_STATES:
            raise ValidationFailed(
                "Use /complete to finish a task; cancel is not available yet.", code="invalid_state"
            )
        task.state = changes["state"]
    due_changed = "due" in changes
    if due_changed:
        new_due: Due = changes["due"]
        diff["due"] = [due_json(due_of(task)), due_json(new_due)]
        _apply_due(task, new_due)
    task.version += 1
    task.updated_at = now
    _event(session, task, actor, now, "updated", before, diff)
    if due_changed or "state" in changes:
        reconcile(session, task, due_of(task), actor.home_timezone, now, date_only_time)
    audit.record(
        session,
        now=now,
        action="task.update",
        result_code="ok",
        owner_id=actor.owner_id,
        actor_kind=actor.kind,
        actor_id=actor.id,
        object_kind="task",
        object_id=task.id,
        metadata={"fields": sorted(diff)},
    )
    return task


def complete_task(
    session: Session,
    *,
    actor: Actor,
    scope: DomainScope,
    now: datetime,
    task_id: uuid.UUID,
    expected_version: int,
    note: str | None,
) -> Task:
    task = get_task(session, actor.owner_id, scope, task_id, for_update=True)
    _check_version(task, expected_version, scope, now, actor.home_timezone)
    if task.state == "completed":
        raise Conflict("Task is already completed.", code="already_completed")
    before = task.state
    task.state, task.completed_at = "completed", now
    task.version += 1
    task.updated_at = now
    _event(session, task, actor, now, "completed", before, {"note": bool(note)})

    cancelled = cancel_pending(session, task.id, now, reason="cancelled")
    audit.record(
        session,
        now=now,
        action="task.complete",
        result_code="ok",
        owner_id=actor.owner_id,
        actor_kind=actor.kind,
        actor_id=actor.id,
        object_kind="task",
        object_id=task.id,
        metadata={"reminders_cancelled": cancelled},
    )
    return task


def reopen_task(
    session: Session,
    *,
    actor: Actor,
    scope: DomainScope,
    now: datetime,
    task_id: uuid.UUID,
    expected_version: int,
    reason: str,
    date_only_time: str,
) -> Task:
    task = get_task(session, actor.owner_id, scope, task_id, for_update=True)
    _check_version(task, expected_version, scope, now, actor.home_timezone)
    if task.state not in ("completed", "cancelled"):
        raise Conflict("Only completed or cancelled tasks can be reopened.", code="not_closed")
    before = task.state
    task.state, task.completed_at = "planned", None
    task.version += 1
    task.updated_at = now
    _event(session, task, actor, now, "reopened", before, {"reason": reason[:500]})
    reconcile(session, task, due_of(task), actor.home_timezone, now, date_only_time)
    audit.record(
        session,
        now=now,
        action="task.reopen",
        result_code="ok",
        owner_id=actor.owner_id,
        actor_kind=actor.kind,
        actor_id=actor.id,
        object_kind="task",
        object_id=task.id,
    )
    return task


def list_tasks(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    now: datetime,
    home_tz: str,
    view: View,
    domain: str | None,
    limit: int,
    cursor: str | None,
) -> tuple[list[Task], str | None]:
    stmt = _scoped(scope, owner_id)
    if domain is not None:
        stmt = stmt.where(Task.domain_id == scope.require(domain))
    open_states = tuple(OPEN_STATES)
    today = local_today(now, home_tz)
    if view in ("today", "upcoming", "open"):
        stmt = stmt.where(Task.state.in_(open_states))
    if view == "completed":
        stmt = stmt.where(Task.state == "completed")
    if view == "today":
        # Due on/before the end of the owner's local today, plus anything overdue.
        end_utc = datetime.combine(today + timedelta(days=1), datetime.min.time(), zone(home_tz))
        stmt = stmt.where(
            or_(
                and_(Task.due_kind == "datetime", Task.due_at < end_utc),
                and_(Task.due_kind == "date", Task.due_date <= today),
            )
        )
    if view == "upcoming":
        start_utc = datetime.combine(today + timedelta(days=1), datetime.min.time(), zone(home_tz))
        stmt = stmt.where(
            or_(
                and_(Task.due_kind == "datetime", Task.due_at >= start_utc),
                and_(Task.due_kind == "date", Task.due_date > today),
            )
        )
    if cursor:
        try:
            ts_s, id_s = base64.urlsafe_b64decode(cursor.encode()).decode().split("|", 1)
            c_ts, c_id = datetime.fromisoformat(ts_s), uuid.UUID(id_s)
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValidationFailed("Invalid cursor.", code="invalid_cursor") from exc
        stmt = stmt.where(
            or_(Task.created_at < c_ts, and_(Task.created_at == c_ts, Task.id < c_id))
        )
    rows = list(
        session.scalars(stmt.order_by(Task.created_at.desc(), Task.id.desc()).limit(limit + 1))
    )
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = base64.urlsafe_b64encode(
            f"{last.created_at.isoformat()}|{last.id}".encode()
        ).decode()
    rows.sort(key=lambda t: _sort_key(t, home_tz))
    return rows, next_cursor


def _sort_key(task: Task, home_tz: str) -> tuple[int, str, int]:
    """Deadline order: dated tasks first (by local date/instant), then undated, priority desc."""
    if task.due_kind == "datetime" and task.due_at is not None:
        return (0, task.due_at.astimezone(UTC).isoformat(), -task.priority)
    if task.due_kind == "date" and task.due_date is not None:
        end_of_day = local_time_on(task.due_date, time(23, 59, 59), task.due_timezone or home_tz)
        return (0, end_of_day.isoformat(), -task.priority)
    return (1, "", -task.priority)


def history(session: Session, task_id: uuid.UUID) -> list[dict[str, Any]]:
    events = session.scalars(
        select(TaskEvent)
        .where(TaskEvent.task_id == task_id)
        .order_by(TaskEvent.occurred_at, TaskEvent.task_version)
    )
    return [
        {
            "type": e.event_type,
            "previous_state": e.previous_state,
            "new_state": e.new_state,
            "version": e.task_version,
            "actor": e.actor_kind,
            "change": e.change_json,
            "occurred_at": e.occurred_at.isoformat(),
        }
        for e in events
    ]


def reminders(session: Session, task_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(ReminderInstance)
        .where(ReminderInstance.task_id == task_id)
        .order_by(ReminderInstance.created_at)
    )
    return [
        {
            "id": str(r.id),
            "kind": r.kind,
            "fire_at": r.fire_at.isoformat(),
            "state": r.state,
            "task_version": r.task_version,
        }
        for r in rows
    ]
