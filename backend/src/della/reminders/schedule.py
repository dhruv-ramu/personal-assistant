"""Device notification schedule, client receipts and status.

The server decides *which* reminders a device should hold locally (bounded, deterministic); the
device reports what iOS actually accepted. A receipt means "iOS accepted a pending request", never
"the owner saw it"."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from della.config import Settings
from della.core.errors import NotFound, ValidationFailed
from della.domain.dates import zone
from della.domain.domains import DomainScope
from della.jobs import heartbeat, queue
from della.models import (
    DeviceNotificationState,
    NotificationAttempt,
    ReminderInstance,
    SecurityDomain,
    Task,
)
from della.reminders.policies import HIGH_PRIORITY, PRIORITY_LABELS
from della.reminders.service import (
    OPEN_STATES,
    parse_request_id,
    read_prefs,
    request_id,
)

ACTION_CATEGORY = "DELLA_REMINDER"
REDACTED_TITLE = "Della reminder"
REDACTED_BODY = "Open Della to see details."
SCHEDULE_TTL = timedelta(hours=24)


def _iso(d: datetime | None) -> str | None:
    return d.isoformat().replace("+00:00", "Z") if d else None


@dataclass(frozen=True)
class Candidate:
    fire_at: datetime
    priority: int
    id: uuid.UUID


def select_for_device(items: list[Candidate], cap: int, reserve: int) -> list[Candidate]:
    """Deterministic subset for a device's bounded local schedule.

    Up to `reserve` slots go to high-priority reminders (earliest first); the rest are filled by
    fire time across all priorities, so distant high-priority items never starve near-term ones.
    Ties break on reminder UUID. Output is sorted by fire time."""
    ordered = sorted(items, key=lambda c: (c.fire_at, -c.priority, str(c.id)))
    chosen: dict[uuid.UUID, Candidate] = {}
    for c in ordered:
        if len(chosen) >= min(reserve, cap):
            break
        if c.priority >= HIGH_PRIORITY:
            chosen[c.id] = c
    for c in ordered:
        if len(chosen) >= cap:
            break
        chosen.setdefault(c.id, c)
    return sorted(chosen.values(), key=lambda c: (c.fire_at, -c.priority, str(c.id)))


def due_text(task: Task) -> str | None:
    if task.due_kind == "datetime" and task.due_at is not None:
        local = task.due_at.astimezone(zone(task.due_timezone or "UTC"))
        hour = local.strftime("%I").lstrip("0")
        return f"Due {local:%a}, {local:%b} {local.day} · {hour}:{local:%M %p} {local.tzname()}"
    if task.due_kind == "date" and task.due_date is not None:
        d = task.due_date
        return f"Due {d:%a}, {d:%b} {d.day} (date only)"
    return None


def _content(task: Task, inst: ReminderInstance, redact: bool) -> tuple[str, str]:
    if redact:
        return REDACTED_TITLE, REDACTED_BODY
    prefix = {"snooze": "Snoozed reminder", "escalation": "Still not acknowledged"}.get(inst.kind)
    due = due_text(task)
    body = " · ".join(x for x in (prefix, due) if x) or "Reminder"
    return task.title[:120], body[:200]


def _device_state(
    session: Session, device_id: uuid.UUID, owner_id: uuid.UUID, now: datetime
) -> DeviceNotificationState:
    session.execute(
        insert(DeviceNotificationState)
        .values(device_id=device_id, owner_id=owner_id, permission="unknown", updated_at=now)
        .on_conflict_do_nothing(index_elements=["device_id"])
    )
    row = session.scalar(
        select(DeviceNotificationState)
        .where(DeviceNotificationState.device_id == device_id)
        .with_for_update()
    )
    assert row is not None
    return row


def build_schedule(
    session: Session,
    *,
    owner_id: uuid.UUID,
    device_id: uuid.UUID,
    scope: DomainScope,
    now: datetime,
    settings: Settings,
    home_tz: str,
    horizon_days: int,
) -> dict[str, Any]:
    prefs = read_prefs(session, owner_id)
    horizon_days = max(1, min(horizon_days, settings.reminder_schedule_horizon_days))
    horizon_end = now + timedelta(days=horizon_days)
    rows = session.execute(
        select(ReminderInstance, Task, SecurityDomain.default_classification)
        .join(Task, Task.id == ReminderInstance.task_id)
        .join(SecurityDomain, SecurityDomain.id == Task.domain_id)
        .where(
            ReminderInstance.owner_id == owner_id,
            ReminderInstance.state == "scheduled",
            ReminderInstance.fire_at > now,
            Task.owner_id == owner_id,
            Task.domain_id.in_(scope.ids),
            Task.state.in_(tuple(OPEN_STATES)),
            Task.deleted_at.is_(None),
            Task.notifications_muted.is_(False),
        )
        .order_by(ReminderInstance.fire_at, ReminderInstance.id)
    ).all()
    in_horizon = [r for r in rows if r[0].fire_at <= horizon_end]
    picked = select_for_device(
        [Candidate(r[0].fire_at, r[1].priority, r[0].id) for r in in_horizon],
        settings.reminder_max_local_pending,
        settings.reminder_high_priority_reserve,
    )
    by_id = {r[0].id: r for r in in_horizon}
    items: list[dict[str, Any]] = []
    for c in picked:
        inst, task, classification = by_id[c.id]
        redact = prefs.redact_on_lock_screen or classification == "restricted"
        title, body = _content(task, inst, redact)
        items.append(
            {
                "reminder_id": str(inst.id),
                "task_id": str(task.id),
                "task_version": task.version,
                "request_id": request_id(inst.id),
                "fire_at": _iso(inst.fire_at),
                "kind": inst.kind,
                "parent_reminder_id": str(inst.parent_id) if inst.parent_id else None,
                "priority": task.priority,
                "priority_label": PRIORITY_LABELS.get(task.priority, "normal"),
                "display_title": title,
                "display_body": body,
                "redact_on_lock_screen": redact,
                "action_category": ACTION_CATEGORY,
                "thread_id": f"della.task.{task.id}",
            }
        )
    check_ins = _check_ins(prefs, now, home_tz) if settings.notifications_local_enabled else []
    state = _device_state(session, device_id, owner_id, now)
    state.last_schedule_fetch_at = now
    state.last_fetched_revision = prefs.schedule_revision
    state.updated_at = now
    return {
        "schedule_revision": prefs.schedule_revision,
        "generated_at": _iso(now),
        "server_now": _iso(now),
        "expires_at": _iso(now + SCHEDULE_TTL),
        "timezone": home_tz,
        "horizon_days": horizon_days,
        "local_notifications_enabled": settings.notifications_local_enabled,
        "items": items if settings.notifications_local_enabled else [],
        # Opt-in daily check-ins: finite, dated instances (next 7 days), never infinite repeats.
        "check_ins": check_ins,
        "counts": {
            "pending_in_horizon": len(in_horizon),
            "pending_beyond_horizon": len(rows) - len(in_horizon),
            "selected_for_device": len(items) if settings.notifications_local_enabled else 0,
            "omitted_by_cap": len(in_horizon) - len(items),
        },
        "client_policy": {
            "max_pending": settings.reminder_max_local_pending,
            "high_priority_reserve": settings.reminder_high_priority_reserve,
            "reconcile_on_foreground": True,
            "stale_after_seconds": int(SCHEDULE_TTL.total_seconds()),
        },
    }


CHECKIN_DAYS = 7


def _check_ins(prefs: Any, now: datetime, home_tz: str) -> list[dict[str, Any]]:
    from della.domain.dates import local_time_on, local_today
    from della.reminders.planner import parse_hhmm

    out: list[dict[str, Any]] = []
    today = local_today(now, home_tz)
    kinds = [
        (
            "morning_checkin",
            prefs.morning_checkin_enabled,
            prefs.morning_checkin_time,
            "Plan your day",
            "Pick what matters today from your Della tasks.",
        ),
        (
            "evening_review",
            prefs.evening_review_enabled,
            prefs.evening_review_time,
            "Evening review",
            "Check off what you finished today.",
        ),
    ]
    for k in range(CHECKIN_DAYS + 1):
        day = today + timedelta(days=k)
        for kind, enabled, hhmm, title, body in kinds:
            if not enabled:
                continue
            fire = local_time_on(day, parse_hhmm(hhmm), home_tz)
            if fire <= now:
                continue
            out.append(
                {
                    "request_id": f"della.checkin.{kind}.{day.isoformat()}",
                    "kind": kind,
                    "date": day.isoformat(),
                    "fire_at": _iso(fire),
                    "display_title": title,
                    "display_body": body,
                }
            )
    return sorted(out, key=lambda c: c["fire_at"])[: CHECKIN_DAYS * 2]


def record_receipt(
    session: Session,
    *,
    owner_id: uuid.UUID,
    device_id: uuid.UUID,
    scope: DomainScope,
    now: datetime,
    body: Any,
) -> dict[str, Any]:
    if body.device_id is not None and body.device_id != device_id:
        # A device may only report for itself. Same response as an unknown device.
        raise NotFound("Device not found.")
    prefs = read_prefs(session, owner_id)
    if body.schedule_revision > prefs.schedule_revision:
        raise ValidationFailed("Unknown schedule revision.", code="invalid_schedule_revision")
    if body.timezone:
        zone(body.timezone)

    wanted: dict[uuid.UUID, tuple[str, str, str | None]] = {}
    for rid in body.scheduled:
        u = parse_request_id(rid)
        if u is not None:
            wanted[u] = (rid, "local_schedule_confirmed", None)
    for f in body.failed:
        u = parse_request_id(f.request_id)
        if u is not None:
            wanted[u] = (f.request_id, "local_schedule_failed", f.error_code)
    owned: set[uuid.UUID] = set()
    if wanted:
        owned = set(
            session.scalars(
                select(ReminderInstance.id)
                .join(Task, Task.id == ReminderInstance.task_id)
                .where(
                    ReminderInstance.id.in_(list(wanted)),
                    ReminderInstance.owner_id == owner_id,
                    Task.domain_id.in_(scope.ids),
                )
            )
        )
    accepted = 0
    for rid_uuid in owned:
        rid, state, err = wanted[rid_uuid]
        inserted = session.execute(
            insert(NotificationAttempt)
            .values(
                id=uuid.uuid4(),
                reminder_instance_id=rid_uuid,
                channel="local_iphone",
                attempted_at=now,
                device_id=device_id,
                request_id=rid,
                schedule_revision=body.schedule_revision,
                state=state,
                provider_error=err,
            )
            .on_conflict_do_nothing(
                index_elements=["reminder_instance_id", "device_id", "state"],
                # Literal predicate: a bound parameter here stops Postgres matching the partial
                # unique index once psycopg switches to server-side prepared statements.
                index_where=text("channel = 'local_iphone'"),
            )
            .returning(NotificationAttempt.id)
        ).scalar_one_or_none()
        accepted += inserted is not None
    rejected = (len(body.scheduled) + len(body.failed)) - len(owned)

    state_row = _device_state(session, device_id, owner_id, now)
    state_row.permission = body.permission
    state_row.permission_observed_at = now
    state_row.last_receipt_at = now
    state_row.last_applied_revision = max(
        state_row.last_applied_revision or 0, body.schedule_revision
    )
    state_row.pending_local_count = body.pending_count
    state_row.next_local_fire_at = body.next_fire_at
    state_row.active_timezone = body.timezone
    state_row.last_error = (
        f"{len(body.failed)} request(s) failed: {body.failed[0].error_code}"[:200]
        if body.failed
        else None
    )
    state_row.updated_at = now
    return {
        "recorded": accepted,
        "already_recorded": len(owned) - accepted,
        "rejected": rejected,
        "current_revision": prefs.schedule_revision,
        "stale": body.schedule_revision < prefs.schedule_revision,
    }


# --------------------------------------------------------------------------- status


def reminder_service_status(session: Session, now: datetime, settings: Settings) -> dict[str, Any]:
    beats = heartbeat.status(session, now, settings.heartbeat_stale_seconds)
    lag = queue.oldest_ready_age_seconds(session, now)
    expired = queue.expired_leases(session, now)
    counts = queue.counts(session)
    reasons: list[str] = []
    for comp in ("scheduler", "worker"):
        if beats[comp]["status"] != "ok":
            reasons.append(f"{comp}_{beats[comp]['status']}")
    if lag is not None and lag > settings.reminder_queue_lag_seconds:
        reasons.append("queue_lag")
    if expired:
        reasons.append("expired_leases")
    if counts.get("dead", 0):
        reasons.append("dead_letters")
    both_down = beats["scheduler"]["status"] != "ok" and beats["worker"]["status"] != "ok"
    status = "ready" if not reasons else ("unhealthy" if both_down else "degraded")
    return {
        "status": status,
        "reasons": reasons,
        "scheduler": beats["scheduler"],
        "worker": beats["worker"],
        "oldest_ready_job_age_seconds": lag,
        "expired_leases": expired,
        "jobs": counts,
    }


def device_status(
    session: Session, device_id: uuid.UUID, owner_id: uuid.UUID, now: datetime, settings: Settings
) -> dict[str, Any]:
    prefs = read_prefs(session, owner_id)
    row = session.get(DeviceNotificationState, device_id)
    current = prefs.schedule_revision
    if row is None or row.last_receipt_at is None:
        label = "not_set_up"
        stale = True
    else:
        age = (now - row.last_receipt_at).total_seconds()
        stale = age > settings.device_sync_stale_seconds
        if row.permission == "denied":
            label = "permission_denied"
        elif row.permission in ("not_determined", "unknown"):
            label = "needs_permission"
        elif stale:
            label = "stale"
        elif (row.last_applied_revision or 0) < current:
            label = "out_of_date"
        else:
            label = "in_sync"
    return {
        "status": label,
        "permission": row.permission if row else "unknown",
        "permission_observed_at": _iso(row.permission_observed_at) if row else None,
        "last_receipt_at": _iso(row.last_receipt_at) if row else None,
        "last_schedule_fetch_at": _iso(row.last_schedule_fetch_at) if row else None,
        "last_applied_revision": row.last_applied_revision if row else None,
        "current_revision": current,
        "pending_local_count": row.pending_local_count if row else None,
        "next_local_fire_at": _iso(row.next_local_fire_at) if row else None,
        "last_error": row.last_error if row else None,
        "stale": stale,
    }


def notification_status(
    session: Session,
    *,
    device_id: uuid.UUID,
    owner_id: uuid.UUID,
    now: datetime,
    settings: Settings,
) -> dict[str, Any]:
    device = device_status(session, device_id, owner_id, now, settings)
    service = reminder_service_status(session, now, settings)
    remote = "enabled_but_not_implemented" if settings.apns_enabled else "not_configured"
    local_ok = settings.notifications_local_enabled and device["status"] == "in_sync"
    return {
        "local": {"enabled_on_server": settings.notifications_local_enabled, "this_device": device},
        "remote_push": {"status": remote, "channel": "apns"},
        "reminder_service": service,
        # What can actually alert the owner right now. Never "protected" without evidence.
        "coverage": "local_iphone" if local_ok else "none_verified",
        "cloud_monitor": "not_deployed",
        "note": (
            "Alerts come from notifications scheduled on this iPhone. New reminders reach the phone"
            " only when the app syncs; the server cannot alert an offline phone without APNs."
        ),
        # Gate A fields kept for older app builds.
        "server_push": remote,
        "delivery_sink": settings.notification_sink,
    }
