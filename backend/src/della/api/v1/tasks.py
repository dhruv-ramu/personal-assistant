from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Query
from sqlalchemy.orm import Session

from della.api.deps import Auth, Ctx, IdemKey, IfMatch, actor_of, envelope, mutate, parse_if_match
from della.api.schemas import CompleteIn, ReopenIn, TaskCreateIn, TaskPatchIn
from della.db import transaction
from della.domain import tasks as svc

router = APIRouter(prefix="/v1/tasks", tags=["tasks"])


@router.post("")
def create(body: TaskCreateIn, p: Auth, ctx: Ctx, idempotency_key: IdemKey = None) -> Any:
    due = body.due.to_due()

    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        now = ctx.clock.now()
        t = svc.create_task(
            s,
            actor=actor_of(p),
            scope=p.scope,
            now=now,
            title=body.title,
            detail=body.detail,
            priority=body.priority,
            due=due,
            domain=body.security_domain,
            source_kind="direct_user",
            state=body.state,
            date_only_time=ctx.settings.date_only_reminder_time,
        )
        out = svc.serialize(t, p.scope, now, p.home_timezone)
        out["reminders"] = svc.reminders(s, t.id)
        return 201, out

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
    view: Literal["today", "upcoming", "all", "open", "completed"] = "open",
    domain: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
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
        )
        return envelope(
            [svc.serialize(t, p.scope, now, p.home_timezone) for t in rows], next_cursor=nxt
        )


@router.get("/{task_id}")
def get(task_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        now = ctx.clock.now()
        t = svc.get_task(s, p.owner_id, p.scope, task_id)
        out = svc.serialize(t, p.scope, now, p.home_timezone)
        out["history"] = svc.history(s, t.id)
        out["reminders"] = svc.reminders(s, t.id)
        return envelope(out, headers={"ETag": f'"{t.version}"'})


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
    for field in ("title", "detail", "priority", "state"):
        if field in body.model_fields_set:
            changes[field] = getattr(body, field)
    if body.due is not None:
        changes["due"] = body.due.to_due()
    if body.security_domain is not None:
        changes["domain"] = body.security_domain

    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        now = ctx.clock.now()
        t = svc.update_task(
            s,
            actor=actor_of(p),
            scope=p.scope,
            now=now,
            task_id=task_id,
            expected_version=version,
            changes=changes,
            date_only_time=ctx.settings.date_only_reminder_time,
        )
        return 200, svc.serialize(t, p.scope, now, p.home_timezone)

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
        )
        return 200, svc.serialize(t, p.scope, now, p.home_timezone)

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
            date_only_time=ctx.settings.date_only_reminder_time,
        )
        return 200, svc.serialize(t, p.scope, now, p.home_timezone)

    return mutate(
        ctx,
        p,
        scope=f"reopen:{task_id}",
        key=idempotency_key,
        required=False,
        payload={"v": version, "reason": body.reason},
        fn=fn,
    )
