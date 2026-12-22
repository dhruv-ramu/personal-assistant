"""Canonical task ledger. All reads/writes are owner- and domain-scoped."""

from __future__ import annotations

import base64
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

from sqlalchemy import DateTime, Select, and_, case, cast, func, literal, or_, select
from sqlalchemy.orm import Session

from della.audit import log as audit
from della.core.errors import Conflict, NotFound, ValidationFailed
from della.domain import recurrence as rec_mod
from della.domain.dates import NO_DUE, Due, is_overdue, local_time_on, local_today, zone
from della.domain.domains import DomainScope
from della.models import Task, TaskEvent
from della.reminders.policies import DEFAULTS, PRIORITY_LABELS
from della.reminders.service import (
    OPEN_STATES,
    ReminderConfig,
    reconcile_task,
    task_reminders,
)

SETTABLE_STATES = frozenset(OPEN_STATES)
POLICY_SLUGS = frozenset(p.slug for p in DEFAULTS)
MAX_FUTURE = timedelta(days=365 * 5)
# Changing any of these re-plans the task's reminders.
REPLAN_FIELDS = frozenset(
    {"due", "state", "priority", "reminder_policy", "remind_at", "notifications_muted"}
)
View = Literal["today", "upcoming", "all", "open", "completed", "waiting"]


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
        "priority_label": PRIORITY_LABELS.get(task.priority, "normal"),
        "domain": scope.slug_for(task.domain_id),
        "due": due_json(due),
        "is_overdue": is_overdue(due, now, home_tz, open_task=task.state in OPEN_STATES),
        "version": task.version,
        "reminder_policy": task.reminder_policy,
        "remind_at": task.remind_at.isoformat().replace("+00:00", "Z") if task.remind_at else None,
        "notifications_muted": task.notifications_muted,
        "due_source_text": task.due_source_text,
        "recurrence": _recurrence_json(task),
        "series_id": str(task.series_id) if task.series_id else None,
        "occurrence_index": task.occurrence_index,
        "source": {"kind": task.source_kind, "ref": task.source_ref},
        "project": task.project,
        "parent_task_id": str(task.parent_task_id) if task.parent_task_id else None,
        "is_habit": task.is_habit,
        "location_reminder": task.location_reminder,
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
        "created_at": task.created_at.isoformat(),
        "updated_at": task.updated_at.isoformat(),
    }


def _recurrence_json(task: Task) -> dict[str, Any] | None:
    if not task.recurrence:
        return None
    r = rec_mod.Recurrence.from_json(task.recurrence)
    return {**r.to_json(), "description": rec_mod.describe(r)}


def occurrence_date(due: Due) -> date | None:
    """The local calendar date of a deadline (series identity for recurring tasks)."""
    if due.kind == "date":
        return due.on
    if due.kind == "datetime" and due.at is not None and due.timezone:
        return local_today(due.at, due.timezone)
    return None


def _set_recurrence(task: Task, rec: rec_mod.Recurrence | None, due: Due) -> None:
    if rec is None:
        task.recurrence = None
        return
    if due.kind == "none":
        raise ValidationFailed("A repeating task needs a due date.", code="invalid_recurrence")
    task.recurrence = rec.to_json()
    if task.series_id is None:
        task.series_id, task.occurrence_index = task.id, 0
        task.occurrence_on = occurrence_date(due)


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
    reminders: ReminderConfig,
    reminder_policy: str | None = None,
    remind_at: datetime | None = None,
    notifications_muted: bool = False,
    due_source_text: str | None = None,
    recurrence: rec_mod.Recurrence | None = None,
    project: str | None = None,
    parent_task_id: uuid.UUID | None = None,
    is_habit: bool = False,
    location_reminder: dict[str, Any] | None = None,
) -> Task:
    title = title.strip()
    if not title:
        raise ValidationFailed("Title must not be empty.", code="title_required")
    if state not in SETTABLE_STATES:
        raise ValidationFailed("New tasks must start in an open state.", code="invalid_state")
    _check_reminder_fields(reminder_policy, remind_at, now)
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
        reminder_policy=reminder_policy,
        remind_at=remind_at,
        notifications_muted=notifications_muted,
        due_source_text=(due_source_text or None) and due_source_text[:500],
        project=clean_project(project),
        is_habit=is_habit,
        location_reminder=check_location(location_reminder),
    )
    task.parent_task_id = check_parent(
        session, actor.owner_id, scope, parent_task_id, child_id=None, domain_id=task.domain_id
    )
    _apply_due(task, due)
    _set_recurrence(task, recurrence, due)
    if task.is_habit and not task.recurrence:
        raise ValidationFailed("A habit needs a repeat schedule.", code="habit_needs_repeat")
    session.add(task)
    session.flush()
    _event(session, task, actor, now, "created", None, {"due": due_json(due), "priority": priority})
    reconcile_task(
        session, task, home_tz=actor.home_timezone, now=now, cfg=reminders, reason="task_created"
    )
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


def clean_project(value: Any) -> str | None:
    if value is None:
        return None
    p = " ".join(str(value).split())[:80]
    return p or None


def check_location(value: Any) -> dict[str, Any] | None:
    """{label, latitude, longitude, radius_m 50-2000, on: arrive|leave}. Fires on the iPhone only
    (on-device geofence); the server stores it so every device shows and syncs it."""
    if value is None:
        return None
    try:
        lat, lon = float(value["latitude"]), float(value["longitude"])
        radius = int(value.get("radius_m", 150))
        on = value.get("on", "arrive")
        label = " ".join(str(value["label"]).split())[:120]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValidationFailed("Location reminder is incomplete.", code="invalid_location") from exc
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or not 50 <= radius <= 2000:
        raise ValidationFailed("Location reminder is out of range.", code="invalid_location")
    if on not in ("arrive", "leave") or not label:
        raise ValidationFailed(
            "Location reminder needs a place and arrive/leave.", code="invalid_location"
        )
    return {
        "label": label,
        "latitude": round(lat, 6),
        "longitude": round(lon, 6),
        "radius_m": radius,
        "on": on,
    }


def check_parent(
    session: Session,
    owner_id: uuid.UUID,
    scope: DomainScope,
    parent_id: uuid.UUID | None,
    *,
    child_id: uuid.UUID | None,
    domain_id: uuid.UUID,
) -> uuid.UUID | None:
    """One level of subtasks: the parent must be a top-level task in the same domain."""
    if parent_id is None:
        return None
    if child_id is not None and parent_id == child_id:
        raise ValidationFailed("A task can't be its own subtask.", code="invalid_parent")
    parent = get_task(session, owner_id, scope, parent_id)
    if parent.parent_task_id is not None:
        raise ValidationFailed("Subtasks can't have subtasks.", code="invalid_parent")
    if parent.domain_id != domain_id:
        raise ValidationFailed("A subtask must be in its parent's area.", code="invalid_parent")
    if child_id is not None and session.scalar(
        select(Task.id).where(Task.parent_task_id == child_id, Task.deleted_at.is_(None)).limit(1)
    ):
        raise ValidationFailed(
            "A task with subtasks can't become a subtask.", code="invalid_parent"
        )
    return parent.id


def _check_reminder_fields(policy: str | None, remind_at: datetime | None, now: datetime) -> None:
    if policy is not None and policy not in POLICY_SLUGS:
        raise ValidationFailed(
            f"Unknown reminder policy {policy!r}.", code="unknown_reminder_policy"
        )
    if remind_at is not None:
        if remind_at.tzinfo is None:
            raise ValidationFailed("remind_at needs a UTC offset.", code="invalid_remind_at")
        if remind_at > now + MAX_FUTURE:
            raise ValidationFailed("remind_at is too far in the future.", code="invalid_remind_at")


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
    reminders: ReminderConfig,
) -> Task:
    task = get_task(session, actor.owner_id, scope, task_id, for_update=True)
    _check_version(task, expected_version, scope, now, actor.home_timezone)
    if task.state in ("completed", "cancelled") and set(changes) - {
        "title",
        "detail",
        "due_source_text",
    }:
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
    if "reminder_policy" in changes or "remind_at" in changes:
        _check_reminder_fields(changes.get("reminder_policy"), changes.get("remind_at"), now)
    if "recurrence" in changes:
        diff["recurrence"] = True
    for f in ("reminder_policy", "remind_at", "notifications_muted", "due_source_text"):
        if f in changes:
            diff[f] = True
            setattr(task, f, changes[f])
    if "project" in changes:
        diff["project"] = True
        task.project = clean_project(changes["project"])
    if "location_reminder" in changes:
        diff["location_reminder"] = True
        task.location_reminder = check_location(changes["location_reminder"])
    if "parent_task_id" in changes:
        diff["parent_task_id"] = True
        task.parent_task_id = check_parent(
            session,
            actor.owner_id,
            scope,
            changes["parent_task_id"],
            child_id=task.id,
            domain_id=task.domain_id,
        )
    if "is_habit" in changes:
        diff["is_habit"] = True
        task.is_habit = bool(changes["is_habit"])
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
    if "recurrence" in changes:
        _set_recurrence(task, changes["recurrence"], due_of(task))
    elif task.recurrence and task.due_kind == "none":
        raise ValidationFailed("A repeating task needs a due date.", code="invalid_recurrence")
    if task.is_habit and not task.recurrence:
        raise ValidationFailed("A habit needs a repeat schedule.", code="habit_needs_repeat")
    task.version += 1
    task.updated_at = now
    _event(session, task, actor, now, "updated", before, diff)
    if REPLAN_FIELDS & set(changes):
        reconcile_task(
            session,
            task,
            home_tz=actor.home_timezone,
            now=now,
            cfg=reminders,
            reason="task_updated",
        )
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
    reminders: ReminderConfig,
) -> Task:
    task = get_task(session, actor.owner_id, scope, task_id, for_update=True)
    if task.state == "completed":
        raise Conflict(
            "Task is already completed.",
            code="already_completed",
            details={"current": serialize(task, scope, now, actor.home_timezone)},
        )
    _check_version(task, expected_version, scope, now, actor.home_timezone)
    before = task.state
    task.state, task.completed_at = "completed", now
    task.version += 1
    task.updated_at = now
    _event(session, task, actor, now, "completed", before, {"note": bool(note)})

    cancelled = reconcile_task(
        session, task, home_tz=actor.home_timezone, now=now, cfg=reminders, reason="task_completed"
    ).superseded
    nxt = _spawn_next_occurrence(session, task, actor=actor, scope=scope, now=now, cfg=reminders)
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
        metadata={
            "reminders_cancelled": cancelled,
            "next_occurrence": str(nxt.id) if nxt else None,
        },
    )
    return task


def _spawn_next_occurrence(
    session: Session,
    task: Task,
    *,
    actor: Actor,
    scope: DomainScope,
    now: datetime,
    cfg: ReminderConfig,
) -> Task | None:
    """Completing one occurrence creates only the next one (never completes future ones).
    Idempotent: the (series_id, occurrence_on) unique index plus this lookup mean a completion
    that is retried, or completed again after a reopen, never creates a duplicate."""
    if not task.recurrence or task.series_id is None:
        return None
    rec = rec_mod.Recurrence.from_json(task.recurrence)
    due = due_of(task)
    current = task.occurrence_on or occurrence_date(due)
    if current is None:
        return None
    nxt_on = rec_mod.next_occurrence(rec, current, task.occurrence_index or 0, rec.start or current)
    if nxt_on is None:
        return None
    existing = session.scalar(
        select(Task).where(Task.series_id == task.series_id, Task.occurrence_on == nxt_on)
    )
    if existing is not None:
        return existing
    if due.kind == "date":
        nxt_due = Due("date", on=nxt_on, timezone=due.timezone)
    else:
        assert due.at is not None and due.timezone
        wall = due.at.astimezone(zone(due.timezone)).time()
        # DST: a wall time that doesn't exist that day shifts forward (never rejected mid-series).
        nxt_due = Due(
            "datetime", at=local_time_on(nxt_on, wall, due.timezone), timezone=due.timezone
        )
    domain = scope.slug_for(task.domain_id) or "personal"
    child = create_task(
        session,
        actor=actor,
        scope=scope,
        now=now,
        title=task.title,
        detail=task.detail,
        priority=task.priority,
        due=nxt_due,
        domain=domain,
        source_kind="recurrence",
        source_ref=str(task.id),
        reminders=cfg,
        reminder_policy=task.reminder_policy,
        notifications_muted=task.notifications_muted,
        project=task.project,
        parent_task_id=task.parent_task_id,
        location_reminder=task.location_reminder,
    )
    child.is_habit = task.is_habit
    child.recurrence = task.recurrence
    child.series_id = task.series_id
    child.occurrence_index = (task.occurrence_index or 0) + 1
    child.occurrence_on = nxt_on
    session.flush()
    return child


def reopen_task(
    session: Session,
    *,
    actor: Actor,
    scope: DomainScope,
    now: datetime,
    task_id: uuid.UUID,
    expected_version: int,
    reason: str,
    reminders: ReminderConfig,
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
    reconcile_task(
        session, task, home_tz=actor.home_timezone, now=now, cfg=reminders, reason="task_reopened"
    )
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
    state: str | None = None,
    min_priority: int | None = None,
    due_from: date | None = None,
    due_to: date | None = None,
    project: str | None = None,
    parent: uuid.UUID | None = None,
) -> tuple[list[Task], str | None]:
    stmt = _scoped(scope, owner_id)
    if project is not None:
        stmt = stmt.where(Task.project == clean_project(project))
    if parent is not None:
        stmt = stmt.where(Task.parent_task_id == parent)
    if domain is not None:
        stmt = stmt.where(Task.domain_id == scope.require(domain))
    if state is not None:
        stmt = stmt.where(Task.state == state)
    if min_priority is not None:
        stmt = stmt.where(Task.priority >= min_priority)
    if view == "waiting":
        stmt = stmt.where(Task.state.in_(("waiting", "blocked")))
    if due_from is not None or due_to is not None:
        # Local-date window in the owner's zone; date-only deadlines compare as dates.
        lo = due_from or date(1970, 1, 1)
        hi = due_to or date(9999, 12, 30)
        lo_utc = datetime.combine(lo, datetime.min.time(), zone(home_tz))
        hi_utc = datetime.combine(hi + timedelta(days=1), datetime.min.time(), zone(home_tz))
        stmt = stmt.where(
            or_(
                and_(Task.due_kind == "datetime", Task.due_at >= lo_utc, Task.due_at < hi_utc),
                and_(Task.due_kind == "date", Task.due_date >= lo, Task.due_date <= hi),
            )
        )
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
    # Deadline order across *all* pages (keyset on the sort key, not created_at): the instant a
    # task is due (date-only = end of that local day in its zone), undated last, then higher
    # priority first, then id. The same key orders the SQL and encodes the cursor.
    inst = _deadline_expr(home_tz)
    negp = -Task.priority
    if cursor:
        try:
            tag, ts_s, p_s, id_s = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
            if tag != "d1":
                raise ValueError(tag)
            c_ts, c_p, c_id = datetime.fromisoformat(ts_s), int(p_s), uuid.UUID(id_s)
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValidationFailed("Invalid cursor.", code="invalid_cursor") from exc
        stmt = stmt.where(
            or_(
                inst > c_ts,
                and_(inst == c_ts, negp > c_p),
                and_(inst == c_ts, negp == c_p, Task.id > c_id),
            )
        )
    rows = list(session.scalars(stmt.order_by(inst, negp, Task.id).limit(limit + 1)))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        key = _deadline_value(last, home_tz)
        next_cursor = base64.urlsafe_b64encode(
            f"d1|{key.isoformat()}|{-last.priority}|{last.id}".encode()
        ).decode()
    return rows, next_cursor


_UNDATED = datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC)
_END_OF_DAY = timedelta(hours=23, minutes=59, seconds=59)


def subtasks(session: Session, scope: DomainScope, task: Task) -> list[Task]:
    rows = session.scalars(
        _scoped(scope, task.owner_id).where(Task.parent_task_id == task.id)
    ).all()
    return sorted(rows, key=lambda t: (t.state == "completed", t.created_at))


def projects(session: Session, owner_id: uuid.UUID, scope: DomainScope) -> list[dict[str, Any]]:
    rows = session.execute(
        _scoped(scope, owner_id)
        .with_only_columns(
            Task.project,
            func.count().filter(Task.state.in_(tuple(OPEN_STATES))),
            func.count(),
        )
        .where(Task.project.is_not(None))
        .group_by(Task.project)
        .order_by(Task.project)
    ).all()
    return [{"name": n, "open": o, "total": t} for n, o, t in rows]


def _deadline_expr(home_tz: str) -> Any:
    """SQL twin of `_deadline_value`."""
    day_end = func.timezone(
        func.coalesce(Task.due_timezone, home_tz), cast(Task.due_date, DateTime) + _END_OF_DAY
    )
    return case(
        (and_(Task.due_kind == "datetime", Task.due_at.is_not(None)), Task.due_at),
        (and_(Task.due_kind == "date", Task.due_date.is_not(None)), day_end),
        else_=literal(_UNDATED, DateTime(timezone=True)),
    )


def _deadline_value(task: Task, home_tz: str) -> datetime:
    if task.due_kind == "datetime" and task.due_at is not None:
        return task.due_at
    if task.due_kind == "date" and task.due_date is not None:
        return local_time_on(task.due_date, time(23, 59, 59), task.due_timezone or home_tz)
    return _UNDATED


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
    return task_reminders(session, task_id)
