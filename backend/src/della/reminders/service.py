"""Transactional reminder service. Every function runs inside the caller's transaction.

Lock order (prevents deadlocks): task row -> owner schedule lock (notification_preferences row)
-> reminder_instances rows. Anything that changes reminder instances takes the schedule lock
first and bumps the owner's schedule revision, so devices can tell their copy is stale.

Application services are deliberately separate: `acknowledge` (noticed it), `snooze` (one new
reminder instance later; due date unchanged), task completion (in domain.tasks) and changing the
due date (re-plans). None of them is a synonym for another."""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from della.audit import log as audit
from della.config import Settings
from della.core.errors import Conflict, NotFound, ValidationFailed
from della.domain.dates import NO_DUE, Due, zone
from della.domain.domains import DomainScope
from della.domain.idempotency import request_hash
from della.jobs import queue
from della.models import (
    Job,
    NotificationAttempt,
    NotificationInteraction,
    NotificationPreferences,
    ReminderInstance,
    ScheduleRevision,
    Task,
)
from della.reminders.planner import Plan, PlanInput, QuietHours, parse_hhmm, plan
from della.reminders.policies import (
    DATE_ONLY_NONE,
    DEFAULTS,
    PolicySpec,
    ensure_defaults,
    load_policies,
)

log = logging.getLogger("della.reminders")

OPEN_STATES = frozenset(
    {"captured", "clarification_needed", "planned", "active", "waiting", "blocked"}
)
REMINDER_JOB = "reminder.fire"
REQUEST_PREFIX = "della.rem."


@dataclass(frozen=True)
class ReminderConfig:
    date_only_time: str = "09:00"
    max_per_task_per_day: int = 6
    max_per_owner_per_day: int = 40
    max_snooze_minutes: int = 24 * 60
    max_snoozes: int = 12
    notification_sink: str = "none"
    apns_enabled: bool = False

    @classmethod
    def from_settings(cls, s: Settings) -> ReminderConfig:
        return cls(
            date_only_time=s.date_only_reminder_time,
            max_per_task_per_day=s.reminder_max_per_task_per_day,
            max_per_owner_per_day=s.reminder_max_per_owner_per_day,
            max_snooze_minutes=s.reminder_max_snooze_minutes,
            max_snoozes=s.reminder_max_snoozes,
            notification_sink=s.notification_sink,
            apns_enabled=s.apns_enabled,
        )


def request_id(reminder_id: uuid.UUID | str) -> str:
    """Stable local-notification identifier. Instances are immutable (a change of plan creates a
    new instance), so the reminder UUID alone identifies one alert; titles are never used."""
    return f"{REQUEST_PREFIX}{reminder_id}"


def parse_request_id(value: str) -> uuid.UUID | None:
    if not value.startswith(REQUEST_PREFIX):
        return None
    try:
        return uuid.UUID(value[len(REQUEST_PREFIX) :])
    except ValueError:
        return None


# --------------------------------------------------------------------------- schedule lock


def schedule_lock(
    session: Session, owner_id: uuid.UUID, now: datetime, cfg: ReminderConfig
) -> NotificationPreferences:
    created = session.execute(
        insert(NotificationPreferences)
        .values(owner_id=owner_id, updated_at=now, schedule_revision=0, version=1)
        .on_conflict_do_nothing(index_elements=["owner_id"])
        .returning(NotificationPreferences.owner_id)
    ).scalar_one_or_none()
    if created is not None:
        ensure_defaults(session, owner_id, now, cfg.date_only_time)
    prefs = session.scalar(
        select(NotificationPreferences)
        .where(NotificationPreferences.owner_id == owner_id)
        .with_for_update()
    )
    assert prefs is not None
    return prefs


def read_prefs(session: Session, owner_id: uuid.UUID) -> NotificationPreferences:
    """Read-only view; an owner who never touched settings gets transient defaults."""
    prefs = session.get(NotificationPreferences, owner_id)
    if prefs is not None:
        return prefs
    return NotificationPreferences(
        owner_id=owner_id,
        default_timed_policy="standard",
        date_only_policy=DATE_ONLY_NONE,
        quiet_enabled=False,
        quiet_start="22:00",
        quiet_end="08:00",
        quiet_timezone=None,
        quiet_action="defer",
        quiet_high_priority_action="defer",
        redact_on_lock_screen=True,
        escalation_enabled=True,
        morning_checkin_enabled=False,
        morning_checkin_time="08:30",
        evening_review_enabled=False,
        evening_review_time="20:30",
        thread_brief_enabled=True,
        thread_brief_time="08:00",
        thread_wrap_enabled=False,
        thread_wrap_time="20:00",
        thread_nudges_enabled=True,
        thread_weekly_enabled=True,
        schedule_revision=0,
        version=1,  # matches the row schedule_lock() creates, so the first If-Match succeeds
    )


def read_policies(
    session: Session, owner_id: uuid.UUID, cfg: ReminderConfig
) -> dict[str, PolicySpec]:
    found = load_policies(session, owner_id)
    if found:
        return found
    out: dict[str, PolicySpec] = {}
    for p in DEFAULTS:
        if p.date_only_time:
            p = PolicySpec(**{**p.__dict__, "date_only_time": cfg.date_only_time})
        out[p.slug] = p
    return out


def bump_revision(
    session: Session, prefs: NotificationPreferences, now: datetime, reason: str
) -> int:
    prefs.schedule_revision += 1
    session.add(
        ScheduleRevision(
            owner_id=prefs.owner_id,
            revision=prefs.schedule_revision,
            reason=reason[:40],
            created_at=now,
        )
    )
    return prefs.schedule_revision


def quiet_hours(prefs: NotificationPreferences, home_tz: str) -> QuietHours:
    return QuietHours(
        enabled=prefs.quiet_enabled,
        start=parse_hhmm(prefs.quiet_start),
        end=parse_hhmm(prefs.quiet_end),
        timezone=prefs.quiet_timezone or home_tz,
        action=prefs.quiet_action,
        high_priority_action=prefs.quiet_high_priority_action,
    )


def resolve_policy(
    due: Due,
    requested: str | None,
    prefs: NotificationPreferences,
    policies: dict[str, PolicySpec],
) -> PolicySpec | None:
    if due.kind == "datetime":
        p = policies.get(requested or "")
        if p is not None and p.applies_to == "timed":
            return p
        return policies.get(prefs.default_timed_policy)
    if due.kind == "date":
        p = policies.get(requested or "")
        if p is not None and p.applies_to == "date_only":
            return p
        return policies.get(prefs.date_only_policy)
    return None


def plan_for(
    *,
    due: Due,
    priority: int,
    remind_at: datetime | None,
    requested_policy: str | None,
    prefs: NotificationPreferences,
    policies: dict[str, PolicySpec],
    home_tz: str,
    now: datetime,
    cfg: ReminderConfig,
) -> tuple[Plan, PolicySpec | None]:
    policy = resolve_policy(due, requested_policy, prefs, policies)
    result = plan(
        PlanInput(
            due=due,
            priority=priority,
            now=now,
            home_tz=home_tz,
            policy=policy,
            remind_at=remind_at,
            quiet=quiet_hours(prefs, home_tz),
            escalation_enabled=prefs.escalation_enabled,
            max_per_task_per_day=cfg.max_per_task_per_day,
        )
    )
    return result, policy


# --------------------------------------------------------------------------- instances


def _cancel(session: Session, rows: list[ReminderInstance], now: datetime, state: str) -> None:
    for r in rows:
        r.state = state
        r.cancelled_at = now
        if r.job_id is not None:
            # Pending jobs are cancelled; a job already leased re-checks the instance state and
            # finishes as a no-op (audited by the handler).
            session.execute(
                update(Job)
                .where(Job.id == r.job_id, Job.state.in_(("pending", "retry")))
                .values(state="cancelled", completed_at=now)
            )


def _live(session: Session, task_id: uuid.UUID) -> list[ReminderInstance]:
    return list(
        session.scalars(
            select(ReminderInstance)
            .where(ReminderInstance.task_id == task_id, ReminderInstance.state == "scheduled")
            .order_by(ReminderInstance.fire_at, ReminderInstance.id)
            .with_for_update()
        )
    )


def _new_instance(
    session: Session,
    *,
    task: Task,
    kind: str,
    fire_at: datetime,
    now: datetime,
    revision: int,
    offset: int | None = None,
    stage: int = 0,
    parent_id: uuid.UUID | None = None,
    policy: PolicySpec | None = None,
    snooze_count: int = 0,
    dedupe: str,
) -> ReminderInstance:
    inst = ReminderInstance(
        id=uuid.uuid4(),
        owner_id=task.owner_id,
        domain_id=task.domain_id,
        task_id=task.id,
        task_version=task.version,
        kind=kind,
        offset_minutes=offset,
        fire_at=fire_at,
        state="scheduled",
        escalation_stage=stage,
        snooze_count=snooze_count,
        parent_id=parent_id,
        policy_slug=policy.slug if policy else None,
        policy_version=policy.version if policy else None,
        schedule_revision=revision,
        dedupe_key=dedupe[:200],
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


def _owner_day_counts(
    session: Session, owner_id: uuid.UUID, exclude_task: uuid.UUID, home_tz: str
) -> dict[Any, int]:
    rows = session.scalars(
        select(ReminderInstance.fire_at).where(
            ReminderInstance.owner_id == owner_id,
            ReminderInstance.state == "scheduled",
            ReminderInstance.task_id != exclude_task,
        )
    )
    counts: dict[Any, int] = defaultdict(int)
    tz = zone(home_tz)
    for fire_at in rows:
        counts[fire_at.astimezone(tz).date()] += 1
    return counts


@dataclass
class ReconcileResult:
    created: list[ReminderInstance]
    superseded: int
    skipped: list[dict[str, Any]]
    revision: int
    policy: str | None


def task_due(task: Task) -> Due:
    if task.due_kind == "datetime":
        return Due("datetime", at=task.due_at, timezone=task.due_timezone)
    if task.due_kind == "date":
        return Due("date", on=task.due_date, timezone=task.due_timezone)
    return NO_DUE


def reconcile_task(
    session: Session,
    task: Task,
    *,
    home_tz: str,
    now: datetime,
    cfg: ReminderConfig,
    reason: str,
    prefs: NotificationPreferences | None = None,
) -> ReconcileResult:
    """Supersede the task's live reminders and plan fresh ones for its current version, all in
    the caller's transaction. Rollback leaves neither new instances nor their jobs."""
    prefs = prefs or schedule_lock(session, task.owner_id, now, cfg)
    live = _live(session, task.id)
    closed = task.state not in OPEN_STATES or task.deleted_at is not None
    end_state = "cancelled" if closed or task.notifications_muted else "superseded"
    _cancel(session, live, now, end_state)
    revision = bump_revision(session, prefs, now, reason)
    created: list[ReminderInstance] = []
    skipped: list[dict[str, Any]] = []
    policy_slug: str | None = None
    if not closed and not task.notifications_muted:
        policies = load_policies(session, task.owner_id)
        result, policy = plan_for(
            due=task_due(task),
            priority=task.priority,
            remind_at=task.remind_at,
            requested_policy=task.reminder_policy,
            prefs=prefs,
            policies=policies,
            home_tz=home_tz,
            now=now,
            cfg=cfg,
        )
        policy_slug = policy.slug if policy else None
        skipped = list(result.skipped)
        day_counts = _owner_day_counts(session, task.owner_id, task.id, home_tz)
        tz = zone(home_tz)
        made: dict[int, ReminderInstance] = {}
        for i, item in enumerate(result.items):
            day = item.fire_at.astimezone(tz).date()
            if day_counts[day] >= cfg.max_per_owner_per_day:
                skipped.append(
                    {
                        "kind": item.kind,
                        "fire_at": item.fire_at.isoformat(),
                        "reason": "owner_daily_cap",
                    }
                )
                continue
            parent = made.get(item.parent_index) if item.parent_index is not None else None
            if item.parent_index is not None and parent is None:
                continue
            day_counts[day] += 1
            made[i] = _new_instance(
                session,
                task=task,
                kind=item.kind,
                fire_at=item.fire_at,
                now=now,
                revision=revision,
                offset=item.offset_minutes,
                stage=item.stage,
                parent_id=parent.id if parent else None,
                policy=policy if item.kind != "manual" else None,
                dedupe=(
                    f"t:{task.id}:r{revision}:{item.kind}:{item.offset_minutes}:{item.stage}:"
                    f"{item.fire_at.timestamp():.0f}"
                ),
            )
            created.append(made[i])
    # Sessions don't autoflush: make the new state visible to later queries in this transaction
    # (e.g. the reminder summary returned with the task).
    session.flush()
    if skipped:
        log.info(
            "reminder offsets skipped",
            extra={"task_id": str(task.id), "reasons": sorted({s["reason"] for s in skipped})},
        )
    return ReconcileResult(created, len(live), skipped, revision, policy_slug)


def replan_owner(
    session: Session,
    owner_id: uuid.UUID,
    *,
    home_tz: str,
    now: datetime,
    cfg: ReminderConfig,
    reason: str,
    prefs: NotificationPreferences,
    only_policy: str | None = None,
    limit: int = 1000,
) -> int:
    """Re-plan open tasks after a settings/policy change (bounded)."""
    stmt = (
        select(Task)
        .where(
            Task.owner_id == owner_id,
            Task.state.in_(tuple(OPEN_STATES)),
            Task.deleted_at.is_(None),
            (Task.due_kind != "none") | Task.remind_at.is_not(None),
        )
        .order_by(Task.id)
        .limit(limit)
    )
    n = 0
    for task in session.scalars(stmt):
        if only_policy is not None:
            used = resolve_policy(
                task_due(task), task.reminder_policy, prefs, load_policies(session, owner_id)
            )
            if used is None or used.slug != only_policy:
                continue
        reconcile_task(session, task, home_tz=home_tz, now=now, cfg=cfg, reason=reason, prefs=prefs)
        n += 1
    return n


# --------------------------------------------------------------------------- serialization


def _iso(d: datetime | None) -> str | None:
    return d.isoformat().replace("+00:00", "Z") if d else None


def reminder_json(r: ReminderInstance) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "task_id": str(r.task_id),
        "kind": r.kind,
        "fire_at": _iso(r.fire_at),
        "state": r.state,
        "task_version": r.task_version,
        "offset_minutes": r.offset_minutes,
        "escalation_stage": r.escalation_stage,
        "parent_id": str(r.parent_id) if r.parent_id else None,
        "snooze_count": r.snooze_count,
        "policy": r.policy_slug,
        "schedule_revision": r.schedule_revision,
        "request_id": request_id(r.id),
        "fired_at": _iso(r.fired_at),
        "acknowledged_at": _iso(r.acknowledged_at),
        "snoozed_at": _iso(r.snoozed_at),
    }


def task_reminders(session: Session, task_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(ReminderInstance)
        .where(ReminderInstance.task_id == task_id)
        # Plan generations in order (revision), then time.
        .order_by(ReminderInstance.schedule_revision, ReminderInstance.fire_at, ReminderInstance.id)
    )
    return [reminder_json(r) for r in rows]


def reminder_summary(session: Session, task: Task, now: datetime) -> dict[str, Any]:
    rows = list(
        session.scalars(
            select(ReminderInstance)
            .where(ReminderInstance.task_id == task.id, ReminderInstance.state == "scheduled")
            .order_by(ReminderInstance.fire_at)
        )
    )
    upcoming = [r for r in rows if r.fire_at > now]
    return {
        "policy": task.reminder_policy,
        "muted": task.notifications_muted,
        "upcoming_count": len(upcoming),
        "next_fire_at": _iso(upcoming[0].fire_at) if upcoming else None,
        "remind_at": _iso(task.remind_at),
    }


# --------------------------------------------------------------------------- interactions


@dataclass(frozen=True)
class Interaction:
    owner_id: uuid.UUID
    device_id: uuid.UUID
    scope: DomainScope
    reminder_id: uuid.UUID
    client_event_id: uuid.UUID
    action: str  # acknowledge | snooze
    occurred_at: datetime | None
    base_task_version: int | None
    duration_minutes: int | None = None


def _scoped_reminder(
    session: Session, owner_id: uuid.UUID, scope: DomainScope, reminder_id: uuid.UUID
) -> tuple[ReminderInstance, Task]:
    row = session.execute(
        select(ReminderInstance, Task)
        .join(Task, Task.id == ReminderInstance.task_id)
        .where(
            ReminderInstance.id == reminder_id,
            ReminderInstance.owner_id == owner_id,
            Task.owner_id == owner_id,
            Task.domain_id.in_(scope.ids),
        )
        .with_for_update(of=ReminderInstance)
    ).first()
    if row is None:
        raise NotFound("Reminder not found.")
    return row[0], row[1]


def interact(
    session: Session, i: Interaction, *, now: datetime, cfg: ReminderConfig, home_tz: str
) -> dict[str, Any]:
    if i.action == "snooze":
        d = i.duration_minutes
        if d is None or not 1 <= d <= cfg.max_snooze_minutes:
            raise ValidationFailed(
                f"Snooze must be between 1 and {cfg.max_snooze_minutes} minutes.",
                code="invalid_snooze",
            )
    fingerprint = request_hash({"r": str(i.reminder_id), "a": i.action, "d": i.duration_minutes})
    prior = session.scalar(
        select(NotificationInteraction).where(
            NotificationInteraction.owner_id == i.owner_id,
            NotificationInteraction.client_event_id == i.client_event_id,
        )
    )
    if prior is not None:
        if prior.request_fingerprint != fingerprint:
            raise Conflict(
                "This client_event_id was already used for a different action.",
                code="idempotency_key_reused",
            )
        return {**prior.result_json, "replayed": True}

    prefs = schedule_lock(session, i.owner_id, now, cfg)
    inst, task = _scoped_reminder(session, i.owner_id, i.scope, i.reminder_id)
    task_open = task.state in OPEN_STATES and task.deleted_at is None
    outcome, reason = "applied", None
    new_inst: ReminderInstance | None = None

    if inst.state in ("scheduled", "fired") and task_open:
        children = list(
            session.scalars(
                select(ReminderInstance)
                .where(ReminderInstance.parent_id == inst.id, ReminderInstance.state == "scheduled")
                .with_for_update()
            )
        )
        if i.action == "acknowledge":
            inst.state, inst.acknowledged_at = "acknowledged", now
            _cancel(session, children, now, "cancelled")
            bump_revision(session, prefs, now, "acknowledge")
        else:
            if inst.snooze_count >= cfg.max_snoozes:
                raise ValidationFailed(
                    "This reminder has been snoozed too many times.", code="invalid_snooze"
                )
            assert i.duration_minutes is not None
            inst.state, inst.snoozed_at = "snoozed", now
            _cancel(session, children, now, "cancelled")
            revision = bump_revision(session, prefs, now, "snooze")
            fire = now + timedelta(minutes=i.duration_minutes)
            new_inst = _new_instance(
                session,
                task=task,
                kind="snooze",
                fire_at=fire,
                now=now,
                revision=revision,
                parent_id=inst.id,
                snooze_count=inst.snooze_count + 1,
                dedupe=f"snooze:{inst.id}:{i.client_event_id}",
            )
    elif inst.state == "acknowledged":
        outcome, reason = "noop", "already_acknowledged"
    elif inst.state == "snoozed":
        outcome, reason = "noop", "already_snoozed"
        new_inst = session.scalar(
            select(ReminderInstance)
            .where(ReminderInstance.parent_id == inst.id, ReminderInstance.kind == "snooze")
            .order_by(ReminderInstance.created_at.desc())
            .limit(1)
        )
    else:
        outcome = "stale"
        reason = "task_already_completed" if not task_open else "reminder_superseded"

    result: dict[str, Any] = {
        "outcome": outcome,
        "reason": reason,
        "action": i.action,
        "reminder": reminder_json(inst),
        "new_reminder": reminder_json(new_inst) if new_inst else None,
        "next_fire_at": _iso(new_inst.fire_at) if new_inst else None,
        "task": {
            "id": str(task.id),
            "state": task.state,
            "version": task.version,
            "changed_since_client": (
                i.base_task_version is not None and i.base_task_version != task.version
            ),
        },
        "task_due_changed": False,
        "in_quiet_hours": bool(new_inst and quiet_hours(prefs, home_tz).contains(new_inst.fire_at)),
        "schedule_revision": prefs.schedule_revision,
        "replayed": False,
    }
    session.flush()
    session.add(
        NotificationInteraction(
            owner_id=i.owner_id,
            client_event_id=i.client_event_id,
            device_id=i.device_id,
            reminder_instance_id=inst.id,
            action=i.action,
            occurred_at=i.occurred_at,
            received_at=now,
            request_fingerprint=fingerprint,
            outcome=outcome,
            result_json=result,
        )
    )
    audit.record(
        session,
        now=now,
        action=f"reminder.{i.action}",
        result_code=outcome if reason is None else f"{outcome}:{reason}",
        owner_id=i.owner_id,
        actor_kind="device",
        actor_id=str(i.device_id),
        object_kind="reminder",
        object_id=inst.id,
        metadata={"task_id": str(task.id), "task_version": task.version},
    )
    log.info(
        "reminder interaction",
        extra={
            "reminder_id": str(inst.id),
            "action": i.action,
            "outcome": outcome,
            "reason": reason or "-",
        },
    )
    return result


# --------------------------------------------------------------------------- worker


def fire_due(session: Session, reminder_id: uuid.UUID, now: datetime, cfg: ReminderConfig) -> str:
    """Server-side processing when a reminder's time arrives. Returns an audited reason code.

    The phone's own local notification is the alert in this gate; the server only records that
    the time passed. With APNs disabled it never claims a phone was notified."""
    inst = session.get(ReminderInstance, reminder_id, with_for_update=True)
    if inst is None:
        return "missing"
    if inst.state != "scheduled":
        return f"skipped_{inst.state}"
    task = session.get(Task, inst.task_id)
    if (
        task is None
        or task.state not in OPEN_STATES
        or task.deleted_at is not None
        or task.notifications_muted
    ):
        inst.state, inst.cancelled_at = "obsolete", now
        return "obsolete_task_closed"
    if inst.parent_id is not None and inst.kind == "escalation":
        parent = session.get(ReminderInstance, inst.parent_id)
        if parent is not None and parent.state in (
            "acknowledged",
            "snoozed",
            "superseded",
            "cancelled",
        ):
            inst.state, inst.cancelled_at = "obsolete", now
            return "obsolete_parent_handled"
    inst.state, inst.fired_at = "fired", now
    if cfg.notification_sink == "mock":
        session.add(
            NotificationAttempt(
                reminder_instance_id=inst.id,
                channel="mock_sink",
                attempted_at=now,
                state="accepted_by_mock_sink",
            )
        )
    if cfg.apns_enabled:
        # No APNs adapter exists in this build: record the truth instead of a success.
        session.add(
            NotificationAttempt(
                reminder_instance_id=inst.id,
                channel="apns",
                attempted_at=now,
                state="not_configured",
                provider_error="apns adapter not implemented",
            )
        )
    return "fired_local_channel_only" if cfg.notification_sink != "mock" else "fired_mock_sink"


def reminder_summaries(
    session: Session, tasks: list[Task], now: datetime
) -> dict[uuid.UUID, dict[str, Any]]:
    """Batched `reminder_summary` for list views (one query)."""
    ids = [t.id for t in tasks]
    upcoming: dict[uuid.UUID, list[datetime]] = defaultdict(list)
    if ids:
        for task_id, fire_at in session.execute(
            select(ReminderInstance.task_id, ReminderInstance.fire_at)
            .where(
                ReminderInstance.task_id.in_(ids),
                ReminderInstance.state == "scheduled",
                ReminderInstance.fire_at > now,
            )
            .order_by(ReminderInstance.fire_at)
        ):
            upcoming[task_id].append(fire_at)
    return {
        t.id: {
            "policy": t.reminder_policy,
            "muted": t.notifications_muted,
            "upcoming_count": len(upcoming[t.id]),
            "next_fire_at": _iso(upcoming[t.id][0]) if upcoming[t.id] else None,
            "remind_at": _iso(t.remind_at),
        }
        for t in tasks
    }
