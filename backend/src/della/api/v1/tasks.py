from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Query
from sqlalchemy.orm import Session

from della.api.deps import Auth, Ctx, IdemKey, IfMatch, actor_of, envelope, mutate, parse_if_match
from della.api.schemas import CompleteIn, RecurrenceIn, ReopenIn, TaskCreateIn, TaskPatchIn
from della.db import transaction
from della.domain import recurrence as rec_mod
from della.domain import tasks as svc
from della.domain.dates import Due
from della.reminders.policies import priority_from_input
from della.reminders.service import ReminderConfig, reminder_summaries, reminder_summary

router = APIRouter(prefix="/v1/tasks", tags=["tasks"])


def _rec(r: RecurrenceIn | None, due: Due) -> rec_mod.Recurrence | None:
    if r is None:
        return None
    first = svc.occurrence_date(due)
    if first is None:
        from della.core.errors import ValidationFailed

        raise ValidationFailed("A repeating task needs a due date.", code="invalid_recurrence")
    return rec_mod.validate(
        r.freq, r.interval, r.weekdays, r.month_day_rule, r.count, r.until, first
    )


def _out(s: Session, t: Any, p: Any, now: Any, *, reminders: bool = True) -> dict[str, Any]:
    out = svc.serialize(t, p.scope, now, p.home_timezone)
    out["reminder_summary"] = reminder_summary(s, t, now)
    if reminders:
        out["reminders"] = svc.reminders(s, t.id)
    return out


@router.post("")
def create(body: TaskCreateIn, p: Auth, ctx: Ctx, idempotency_key: IdemKey = None) -> Any:
    due = body.due.to_due()
    priority = priority_from_input(body.priority)
    recurrence = _rec(body.recurrence, due)

    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        now = ctx.clock.now()
        t = svc.create_task(
            s,
            actor=actor_of(p),
            scope=p.scope,
            now=now,
            title=body.title,
            detail=body.detail,
            priority=priority,
            due=due,
            domain=body.security_domain,
            source_kind="direct_user",
            state=body.state,
            reminders=ReminderConfig.from_settings(ctx.settings),
            reminder_policy=body.reminder_policy,
            remind_at=body.remind_at,
            notifications_muted=body.notifications_muted,
            due_source_text=body.due_source_text,
            recurrence=recurrence,
            project=body.project,
            parent_task_id=body.parent_task_id,
            is_habit=body.is_habit,
            location_reminder=body.location_reminder.model_dump()
            if body.location_reminder
            else None,
        )
        return 201, _out(s, t, p, now)

    return mutate(
        ctx,
        p,
        scope="POST /v1/tasks",
        key=idempotency_key,
        required=True,
        payload=body.model_dump(mode="json"),
        fn=fn,
    )


@router.get("")
def list_(
    p: Auth,
    ctx: Ctx,
    view: Literal["today", "upcoming", "all", "open", "completed", "waiting"] = "open",
    domain: str | None = None,
    state: (
        Literal[
            "captured",
            "clarification_needed",
            "planned",
            "active",
            "waiting",
            "blocked",
            "completed",
            "cancelled",
        ]
        | None
    ) = None,
    priority: int | None = Query(None, ge=0, le=4, description="minimum priority"),
    due_from: date | None = None,
    due_to: date | None = None,
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
    project: str | None = Query(None, max_length=80),
    parent: uuid.UUID | None = None,
) -> Any:
    with transaction(ctx.factory) as s:
        now = ctx.clock.now()
        rows, nxt = svc.list_tasks(
            s,
            owner_id=p.owner_id,
            scope=p.scope,
            now=now,
            home_tz=p.home_timezone,
            view=view,
            domain=domain,
            limit=limit,
            cursor=cursor,
            state=state,
            min_priority=priority,
            due_from=due_from,
            due_to=due_to,
            project=project,
            parent=parent,
        )
        sums = reminder_summaries(s, rows, now)
        data = []
        for t in rows:
            item = svc.serialize(t, p.scope, now, p.home_timezone)
            item["reminder_summary"] = sums[t.id]
            data.append(item)
        return envelope(data, next_cursor=nxt)


@router.get("/projects")
def projects(p: Auth, ctx: Ctx) -> Any:
    """Project labels in use, with open-task counts."""
    with transaction(ctx.factory) as s:
        return envelope(svc.projects(s, p.owner_id, p.scope))


@router.get("/{task_id}")
def get(task_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        now = ctx.clock.now()
        t = svc.get_task(s, p.owner_id, p.scope, task_id)
        out = _out(s, t, p, now)
        out["history"] = svc.history(s, t.id)
        out["subtasks"] = [
            svc.serialize(c, p.scope, now, p.home_timezone) for c in svc.subtasks(s, p.scope, t)
        ]
        return envelope(out, headers={"ETag": f'"{t.version}"'})


@router.get("/{task_id}/history")
def task_history(task_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        t = svc.get_task(s, p.owner_id, p.scope, task_id)
        return envelope(svc.history(s, t.id))


@router.get("/{task_id}/reminders")
def task_reminders(task_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        t = svc.get_task(s, p.owner_id, p.scope, task_id)
        return envelope(svc.reminders(s, t.id))


@router.patch("/{task_id}")
def patch(
    task_id: uuid.UUID,
    body: TaskPatchIn,
    p: Auth,
    ctx: Ctx,
    if_match: IfMatch = None,
    idempotency_key: IdemKey = None,
) -> Any:
    version = parse_if_match(if_match)
    changes: dict[str, Any] = {}
    for field in (
        "title",
        "detail",
        "state",
        "reminder_policy",
        "remind_at",
        "notifications_muted",
        "due_source_text",
        "project",
        "parent_task_id",
        "is_habit",
    ):
        if field in body.model_fields_set:
            changes[field] = getattr(body, field)
    if "location_reminder" in body.model_fields_set:
        changes["location_reminder"] = (
            body.location_reminder.model_dump() if body.location_reminder else None
        )
    if "priority" in body.model_fields_set and body.priority is not None:
        changes["priority"] = priority_from_input(body.priority)
    if body.due is not None:
        changes["due"] = body.due.to_due()
    if body.security_domain is not None:
        changes["domain"] = body.security_domain
    recurrence_set = "recurrence" in body.model_fields_set

    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        now = ctx.clock.now()
        if recurrence_set:
            current = svc.get_task(s, p.owner_id, p.scope, task_id)
            due = changes.get("due") or svc.due_of(current)
            changes["recurrence"] = _rec(body.recurrence, due)
        t = svc.update_task(
            s,
            actor=actor_of(p),
            scope=p.scope,
            now=now,
            task_id=task_id,
            expected_version=version,
            changes=changes,
            reminders=ReminderConfig.from_settings(ctx.settings),
        )
        return 200, _out(s, t, p, now)

    return mutate(
        ctx,
        p,
        scope=f"PATCH /v1/tasks/{task_id}",
        key=idempotency_key,
        required=False,
        payload={"v": version, **body.model_dump(mode="json")},
        fn=fn,
    )


@router.post("/{task_id}/complete")
def complete(
    task_id: uuid.UUID,
    p: Auth,
    ctx: Ctx,
    body: CompleteIn | None = None,
    if_match: IfMatch = None,
    idempotency_key: IdemKey = None,
) -> Any:
    version = parse_if_match(if_match)
    note = body.note if body else None

    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        now = ctx.clock.now()
        t = svc.complete_task(
            s,
            actor=actor_of(p),
            scope=p.scope,
            now=now,
            task_id=task_id,
            expected_version=version,
            note=note,
            reminders=ReminderConfig.from_settings(ctx.settings),
        )
        return 200, _out(s, t, p, now)

    return mutate(
        ctx,
        p,
        scope=f"complete:{task_id}",
        key=idempotency_key,
        required=False,
        payload={"v": version, "note": note},
        fn=fn,
    )


@router.post("/{task_id}/reopen")
def reopen(
    task_id: uuid.UUID,
    body: ReopenIn,
    p: Auth,
    ctx: Ctx,
    if_match: IfMatch = None,
    idempotency_key: IdemKey = None,
) -> Any:
    version = parse_if_match(if_match)

    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        now = ctx.clock.now()
        t = svc.reopen_task(
            s,
            actor=actor_of(p),
            scope=p.scope,
            now=now,
            task_id=task_id,
            expected_version=version,
            reason=body.reason,
            reminders=ReminderConfig.from_settings(ctx.settings),
        )
        return 200, _out(s, t, p, now)

    return mutate(
        ctx,
        p,
        scope=f"reopen:{task_id}",
        key=idempotency_key,
        required=False,
        payload={"v": version, "reason": body.reason},
        fn=fn,
    )
