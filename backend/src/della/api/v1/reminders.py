"""Reminders, notification schedule/receipts/status, notification settings, policies, briefing."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from della.api.deps import Auth, Ctx, IdemKey, IfMatch, envelope, mutate, parse_if_match
from della.api.schemas import (
    ClientReceiptIn,
    NotificationSettingsPatchIn,
    PlanIn,
    PolicyPatchIn,
    ReminderActionIn,
    ReminderPreviewIn,
    SnoozeIn,
)
from della.audit import log as audit
from della.core.errors import Conflict, NotFound, ValidationFailed
from della.db import transaction
from della.domain.dates import zone
from della.models import NotificationPreferences, ReminderInstance, ReminderPolicy, Task
from della.reminders import briefing, plans, schedule
from della.reminders.policies import (
    DEFAULTS,
    policy_json,
    priority_from_input,
    validate_hhmm,
    validate_offsets,
)
from della.reminders.service import (
    Interaction,
    ReminderConfig,
    bump_revision,
    interact,
    plan_for,
    read_policies,
    read_prefs,
    reminder_json,
    replan_owner,
    schedule_lock,
)

router = APIRouter(prefix="/v1", tags=["reminders"])


# --------------------------------------------------------------------------- reminders


@router.get("/reminders")
def list_reminders(
    p: Auth,
    ctx: Ctx,
    state: (
        Literal[
            "scheduled",
            "fired",
            "acknowledged",
            "snoozed",
            "superseded",
            "cancelled",
            "obsolete",
            "expired",
        ]
        | None
    ) = None,
    before: datetime | None = None,
    after: datetime | None = None,
    limit: int = Query(100, ge=1, le=500),
) -> Any:
    with transaction(ctx.factory) as s:
        stmt = (
            select(ReminderInstance)
            .join(Task, Task.id == ReminderInstance.task_id)
            .where(ReminderInstance.owner_id == p.owner_id, Task.domain_id.in_(p.scope.ids))
        )
        if state:
            stmt = stmt.where(ReminderInstance.state == state)
        if before:
            stmt = stmt.where(ReminderInstance.fire_at < before)
        if after:
            stmt = stmt.where(ReminderInstance.fire_at > after)
        rows = s.scalars(stmt.order_by(ReminderInstance.fire_at, ReminderInstance.id).limit(limit))
        return envelope([reminder_json(r) for r in rows])


def _act(
    p: Any,
    ctx: Any,
    reminder_id: uuid.UUID,
    body: ReminderActionIn,
    action: str,
    duration: int | None,
) -> Any:
    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        now = ctx.clock.now()
        result = interact(
            s,
            Interaction(
                owner_id=p.owner_id,
                device_id=p.device_id,
                scope=p.scope,
                reminder_id=reminder_id,
                client_event_id=body.client_event_id,
                action=action,
                occurred_at=body.client_observed_at,
                base_task_version=body.base_task_version,
                duration_minutes=duration,
            ),
            now=now,
            cfg=ReminderConfig.from_settings(ctx.settings),
            home_tz=p.home_timezone,
        )
        return 200, result

    # Dedupe lives in notification_interactions (unique client_event_id), which also catches
    # redelivery from a *different* transport path (offline outbox vs notification action).
    # Two concurrent duplicates race on that unique key; the loser retries and replays.
    for attempt in range(2):
        try:
            with transaction(ctx.factory) as s:
                status, result = fn(s)
            return envelope(result, status)
        except IntegrityError as exc:
            if attempt or "notification_interactions" not in str(exc.orig):
                raise
    raise AssertionError("unreachable")


@router.post("/reminders/{reminder_id}/acknowledge")
def acknowledge(reminder_id: uuid.UUID, body: ReminderActionIn, p: Auth, ctx: Ctx) -> Any:
    return _act(p, ctx, reminder_id, body, "acknowledge", None)


@router.post("/reminders/{reminder_id}/snooze")
def snooze(reminder_id: uuid.UUID, body: SnoozeIn, p: Auth, ctx: Ctx) -> Any:
    return _act(p, ctx, reminder_id, body, "snooze", body.duration_minutes)


@router.post("/reminders/preview")
def preview(body: ReminderPreviewIn, p: Auth, ctx: Ctx) -> Any:
    """Exactly what saving this task would schedule (same planner), without saving anything."""
    due = body.due.to_due()
    priority = priority_from_input(body.priority)
    if body.remind_at is not None and body.remind_at.tzinfo is None:
        raise ValidationFailed("remind_at needs a UTC offset.", code="invalid_remind_at")
    cfg = ReminderConfig.from_settings(ctx.settings)
    with transaction(ctx.factory) as s:
        now = ctx.clock.now()
        prefs = read_prefs(s, p.owner_id)
        policies = read_policies(s, p.owner_id, cfg)
        if body.reminder_policy is not None and body.reminder_policy not in policies:
            raise ValidationFailed("Unknown reminder policy.", code="unknown_reminder_policy")
        result, policy = plan_for(
            due=due,
            priority=priority,
            remind_at=body.remind_at,
            requested_policy=body.reminder_policy,
            prefs=prefs,
            policies=policies,
            home_tz=p.home_timezone,
            now=now,
            cfg=cfg,
        )
    return envelope(
        {
            "policy": policy_json(policy) if policy else None,
            "reminders": [
                {
                    "fire_at": i.fire_at.isoformat().replace("+00:00", "Z"),
                    "kind": i.kind,
                    "offset_minutes": i.offset_minutes,
                    "escalation_stage": i.stage,
                }
                for i in result.items
            ],
            "skipped": result.skipped,
            "note": (
                "No timed reminder scheduled."
                if not result.items
                else f"{len(result.items)} reminder(s) will be scheduled."
            ),
        }
    )


# --------------------------------------------------------------------------- policies


@router.get("/reminder-policies")
def list_policies(p: Auth, ctx: Ctx) -> Any:
    cfg = ReminderConfig.from_settings(ctx.settings)
    with transaction(ctx.factory) as s:
        pols = read_policies(s, p.owner_id, cfg)
    order = [d.slug for d in DEFAULTS]
    return envelope([policy_json(pols[k]) for k in order if k in pols])


@router.patch("/reminder-policies/{slug}")
def patch_policy(
    slug: str,
    body: PolicyPatchIn,
    p: Auth,
    ctx: Ctx,
    if_match: IfMatch = None,
    idempotency_key: IdemKey = None,
) -> Any:
    version = parse_if_match(if_match)
    cfg = ReminderConfig.from_settings(ctx.settings)

    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        now = ctx.clock.now()
        prefs = schedule_lock(s, p.owner_id, now, cfg)
        row = s.scalar(
            select(ReminderPolicy)
            .where(ReminderPolicy.owner_id == p.owner_id, ReminderPolicy.slug == slug)
            .with_for_update()
        )
        if row is None:
            raise NotFound("Policy not found.")
        if row.version != version:
            raise Conflict("This policy changed.", code="version_conflict")
        if slug in ("none", "date_only_none"):
            raise ValidationFailed("This policy cannot be edited.", code="policy_read_only")
        if body.offsets_minutes is not None:
            if row.applies_to != "timed":
                raise ValidationFailed(
                    "Date-only policies use a time of day.", code="invalid_offset"
                )
            row.offsets_minutes = validate_offsets(body.offsets_minutes)
        if body.date_only_time is not None:
            if row.applies_to != "date_only":
                raise ValidationFailed("Only date-only policies have a time.", code="invalid_time")
            row.date_only_time = validate_hhmm(body.date_only_time)
        if body.escalate is not None:
            row.escalate = body.escalate
            row.max_escalations = 1 if body.escalate else 0
        if body.escalation_delay_minutes is not None:
            row.escalation_delay_minutes = body.escalation_delay_minutes
        row.version += 1
        row.updated_at = now
        s.flush()
        n = replan_owner(
            s,
            p.owner_id,
            home_tz=p.home_timezone,
            now=now,
            cfg=cfg,
            reason="policy_changed",
            prefs=prefs,
            only_policy=slug,
        )
        audit.record(
            s,
            now=now,
            action="reminder_policy.update",
            result_code="ok",
            owner_id=p.owner_id,
            actor_kind="device",
            actor_id=str(p.device_id),
            object_kind="reminder_policy",
            object_id=row.id,
            metadata={"slug": slug, "replanned_tasks": n},
        )
        from della.reminders.policies import to_spec

        return 200, {**policy_json(to_spec(row)), "replanned_tasks": n}

    return mutate(
        ctx,
        p,
        scope=f"policy:{slug}",
        key=idempotency_key,
        required=False,
        payload={"v": version, **body.model_dump(mode="json")},
        fn=fn,
    )


# --------------------------------------------------------------------------- settings


def _prefs_json(prefs: NotificationPreferences, home_tz: str) -> dict[str, Any]:
    return {
        "default_timed_policy": prefs.default_timed_policy,
        "date_only_policy": prefs.date_only_policy,
        "quiet_hours": {
            "enabled": prefs.quiet_enabled,
            "start": prefs.quiet_start,
            "end": prefs.quiet_end,
            "timezone": prefs.quiet_timezone or home_tz,
            "follows_home_timezone": prefs.quiet_timezone is None,
            "action": prefs.quiet_action,
            "high_priority_action": prefs.quiet_high_priority_action,
        },
        "redact_on_lock_screen": prefs.redact_on_lock_screen,
        "escalation_enabled": prefs.escalation_enabled,
        "morning_checkin": {
            "enabled": prefs.morning_checkin_enabled,
            "time": prefs.morning_checkin_time,
            "available": True,
        },
        "evening_review": {
            "enabled": prefs.evening_review_enabled,
            "time": prefs.evening_review_time,
            "available": True,
        },
        # Messages Della posts in the thread on its own (rule-written; no AI cost).
        "thread": {
            "brief_enabled": prefs.thread_brief_enabled,
            "brief_time": prefs.thread_brief_time,
            "wrap_enabled": prefs.thread_wrap_enabled,
            "wrap_time": prefs.thread_wrap_time,
            "nudges_enabled": prefs.thread_nudges_enabled,
            "weekly_enabled": prefs.thread_weekly_enabled,
        },
        "schedule_revision": prefs.schedule_revision,
        "version": prefs.version,
        "os_focus_note": "iOS Focus and notification settings on the phone always take priority.",
    }


@router.get("/settings/notifications")
def get_settings(p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        prefs = read_prefs(s, p.owner_id)
        out = _prefs_json(prefs, p.home_timezone)
    return envelope(out, headers={"ETag": f'"{out["version"]}"'})


PLANNING_FIELDS = {
    "default_timed_policy",
    "date_only_policy",
    "quiet_enabled",
    "quiet_start",
    "quiet_end",
    "quiet_timezone",
    "quiet_action",
    "quiet_high_priority_action",
    "escalation_enabled",
}
# Check-in changes alter the device schedule (not task reminders): bump the revision only.
CHECKIN_FIELDS = {
    "morning_checkin_enabled",
    "morning_checkin_time",
    "evening_review_enabled",
    "evening_review_time",
}


@router.patch("/settings/notifications")
def patch_settings(
    body: NotificationSettingsPatchIn,
    p: Auth,
    ctx: Ctx,
    if_match: IfMatch = None,
    idempotency_key: IdemKey = None,
) -> Any:
    version = parse_if_match(if_match)
    cfg = ReminderConfig.from_settings(ctx.settings)
    fields = body.model_fields_set
    if body.quiet_timezone:
        zone(body.quiet_timezone)

    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        now = ctx.clock.now()
        prefs = schedule_lock(s, p.owner_id, now, cfg)
        if prefs.version != version:
            raise Conflict(
                "Notification settings changed elsewhere.",
                code="version_conflict",
                details={"current": _prefs_json(prefs, p.home_timezone)},
            )
        pols = read_policies(s, p.owner_id, cfg)
        if body.default_timed_policy is not None:
            pol = pols.get(body.default_timed_policy)
            if pol is None or pol.applies_to != "timed":
                raise ValidationFailed("Unknown timed policy.", code="unknown_reminder_policy")
        if body.date_only_policy is not None:
            pol = pols.get(body.date_only_policy)
            if pol is None or pol.applies_to != "date_only":
                raise ValidationFailed("Unknown date-only policy.", code="unknown_reminder_policy")
        for f in fields:
            setattr(prefs, f, getattr(body, f))
        prefs.version += 1
        prefs.updated_at = now
        n = 0
        if fields & CHECKIN_FIELDS and not fields & PLANNING_FIELDS:
            bump_revision(s, prefs, now, "checkins_changed")
        if fields & PLANNING_FIELDS:
            n = replan_owner(
                s,
                p.owner_id,
                home_tz=p.home_timezone,
                now=now,
                cfg=cfg,
                reason="settings_changed",
                prefs=prefs,
            )
        audit.record(
            s,
            now=now,
            action="notification_settings.update",
            result_code="ok",
            owner_id=p.owner_id,
            actor_kind="device",
            actor_id=str(p.device_id),
            object_kind="notification_settings",
            object_id=p.owner_id,
            metadata={"fields": sorted(fields), "replanned_tasks": n},
        )
        return 200, {**_prefs_json(prefs, p.home_timezone), "replanned_tasks": n}

    return mutate(
        ctx,
        p,
        scope="settings:notifications",
        key=idempotency_key,
        required=False,
        payload={"v": version, **body.model_dump(mode="json", exclude_unset=True)},
        fn=fn,
    )


# --------------------------------------------------------------------------- device schedule


@router.get("/notifications/schedule")
def get_schedule(p: Auth, ctx: Ctx, horizon_days: int = Query(21, ge=1, le=60)) -> Any:
    with transaction(ctx.factory) as s:
        out = schedule.build_schedule(
            s,
            owner_id=p.owner_id,
            device_id=p.device_id,
            scope=p.scope,
            now=ctx.clock.now(),
            settings=ctx.settings,
            home_tz=p.home_timezone,
            horizon_days=horizon_days,
        )
    return envelope(out)


@router.post("/notifications/client-receipts")
def client_receipt(body: ClientReceiptIn, p: Auth, ctx: Ctx) -> Any:
    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        return 200, schedule.record_receipt(
            s,
            owner_id=p.owner_id,
            device_id=p.device_id,
            scope=p.scope,
            now=ctx.clock.now(),
            body=body,
        )

    return mutate(
        ctx,
        p,
        scope="notifications:receipt",
        key=f"receipt:{body.client_event_id}",
        required=True,
        payload=body.model_dump(mode="json"),
        fn=fn,
    )


@router.get("/notifications/status")
def status(p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        out = schedule.notification_status(
            s,
            device_id=p.device_id,
            owner_id=p.owner_id,
            now=ctx.clock.now(),
            settings=ctx.settings,
        )
    return envelope(out)


# --------------------------------------------------------------------------- briefing


@router.get("/briefings/today")
def today(p: Auth, ctx: Ctx, date_: date | None = Query(None, alias="date")) -> Any:
    with transaction(ctx.factory) as s:
        out = briefing.build_briefing(
            s,
            owner_id=p.owner_id,
            device_id=p.device_id,
            scope=p.scope,
            now=ctx.clock.now(),
            home_tz=p.home_timezone,
            day=date_,
            settings=ctx.settings,
        )
    return envelope(out)


# --------------------------------------------------------------------------- daily plan


@router.get("/plans/{day}")
def get_plan(day: date, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        out = plans.get_plan(
            s,
            owner_id=p.owner_id,
            scope=p.scope,
            now=ctx.clock.now(),
            home_tz=p.home_timezone,
            day=day,
        )
    return envelope(out)


@router.put("/plans/{day}")
def put_plan(
    day: date,
    body: PlanIn,
    p: Auth,
    ctx: Ctx,
    if_match: IfMatch = None,
    idempotency_key: IdemKey = None,
) -> Any:
    version = parse_if_match(if_match) if if_match else None

    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        now = ctx.clock.now()
        out = plans.save_plan(
            s,
            owner_id=p.owner_id,
            scope=p.scope,
            now=now,
            home_tz=p.home_timezone,
            day=day,
            task_ids=body.task_ids,
            note=body.note,
            expected_version=version,
        )
        audit.record(
            s,
            now=now,
            action="plan.save",
            result_code="ok",
            owner_id=p.owner_id,
            actor_kind="device",
            actor_id=str(p.device_id),
            object_kind="daily_plan",
            object_id=day.isoformat(),
            metadata={"tasks": len(body.task_ids)},
        )
        return 200, out

    return mutate(
        ctx,
        p,
        scope=f"plan:{day}",
        key=idempotency_key,
        required=False,
        payload={"v": version, **body.model_dump(mode="json")},
        fn=fn,
    )


@router.post("/plans/{day}/review")
def review_plan(day: date, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        out = plans.mark_reviewed(
            s,
            owner_id=p.owner_id,
            scope=p.scope,
            now=ctx.clock.now(),
            home_tz=p.home_timezone,
            day=day,
        )
    return envelope(out)
