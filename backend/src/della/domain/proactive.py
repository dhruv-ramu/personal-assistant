"""Della writes first (ADR-0007).

The scheduler posts short, rule-written messages into the owner's one thread:
- a morning brief (on by default) at the owner's chosen local time,
- an evening wrap-up (off by default),
- a nudge when a timed task is 30+ minutes overdue (at most 3 a day).

Rules, not a model: no AI calls, no cost, nothing changes except the message itself. Every post
is recorded in `proactive_posts` under a unique key, so it happens at most once even if the
scheduler runs twice. Quiet hours always win, and a brief that is more than 3 hours late (the
server was asleep) is skipped instead of arriving at lunchtime. Only personal-domain tasks are
read, because the thread lives in the personal domain.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from della.domain import chat
from della.domain.dates import is_overdue, local_time_on, local_today, zone
from della.domain.domains import DomainScope
from della.domain.tasks import due_of
from della.models import (
    NotificationPreferences,
    ProactivePost,
    SecurityDomain,
    Task,
    User,
)
from della.reminders.planner import parse_hhmm
from della.reminders.service import OPEN_STATES, quiet_hours

PROVIDER = "della.rules"  # model_provider on posted messages: written by rules, not a model
LATE_LIMIT = timedelta(hours=3)
NUDGE_AFTER = timedelta(minutes=30)  # after the reminder at the due time, not on top of it
NUDGE_WINDOW = timedelta(hours=24)
NUDGE_DAILY_CAP = 3
LIST_LIMIT = 5


@dataclass(frozen=True)
class Prefs:
    brief_enabled: bool = True
    brief_time: str = "08:00"
    wrap_enabled: bool = False
    wrap_time: str = "20:00"
    nudges_enabled: bool = True
    weekly_enabled: bool = True


WEEKLY_WEEKDAY = 6  # Sunday
WEEKLY_TIME = "18:00"


def _prefs(row: NotificationPreferences | None) -> Prefs:
    if row is None:
        return Prefs()
    return Prefs(
        row.thread_brief_enabled,
        row.thread_brief_time,
        row.thread_wrap_enabled,
        row.thread_wrap_time,
        row.thread_nudges_enabled,
        row.thread_weekly_enabled,
    )


def run_due(session: Session, now: datetime) -> int:
    """One scheduler tick: post whatever is due for every owner. Returns messages posted."""
    posted = 0
    for owner in session.scalars(select(User)):
        personal = session.scalar(
            select(SecurityDomain.id).where(
                SecurityDomain.owner_id == owner.id, SecurityDomain.slug == "personal"
            )
        )
        if personal is None:
            continue
        row = session.get(NotificationPreferences, owner.id)
        posted += _run_owner(session, owner, personal, _prefs(row), row, now)
    return posted


def _run_owner(
    session: Session,
    owner: User,
    personal: uuid.UUID,
    prefs: Prefs,
    row: NotificationPreferences | None,
    now: datetime,
) -> int:
    tz = owner.home_timezone
    quiet = quiet_hours(row, tz) if row is not None else None
    if quiet is not None and quiet.contains(now):
        return 0
    today = local_today(now, tz)
    scope = DomainScope(by_slug={"personal": personal})
    tasks = list(
        session.scalars(
            select(Task).where(
                Task.owner_id == owner.id,
                Task.domain_id == personal,
                Task.deleted_at.is_(None),
            )
        )
    )
    n = 0
    if prefs.brief_enabled and _due_now(now, today, prefs.brief_time, tz):
        n += _post(
            session,
            owner.id,
            scope,
            "brief",
            f"brief:{today}",
            today,
            now,
            brief_text(tasks, now, tz, today),
        )
    if prefs.wrap_enabled and _due_now(now, today, prefs.wrap_time, tz):
        n += _post(
            session,
            owner.id,
            scope,
            "wrap",
            f"wrap:{today}",
            today,
            now,
            wrap_text(tasks, now, tz, today),
        )
    if prefs.nudges_enabled:
        n += _nudges(session, owner.id, scope, tasks, now, tz, today)
    if (
        prefs.weekly_enabled
        and today.weekday() == WEEKLY_WEEKDAY
        and _due_now(now, today, WEEKLY_TIME, tz)
    ):
        year, week, _ = today.isocalendar()
        n += _post(
            session,
            owner.id,
            scope,
            "weekly",
            f"weekly:{year}-W{week:02d}",
            today,
            now,
            weekly_text(tasks, now, tz, today),
        )
    return n


def _due_now(now: datetime, today: date, hhmm: str, tz: str) -> bool:
    at = local_time_on(today, parse_hhmm(hhmm), tz)
    return at <= now <= at + LATE_LIMIT


def _post(
    session: Session,
    owner_id: uuid.UUID,
    scope: DomainScope,
    kind: str,
    key: str,
    local_date: date,
    now: datetime,
    body: str,
    ref_task_id: uuid.UUID | None = None,
) -> int:
    post_id = session.scalar(
        insert(ProactivePost)
        .values(
            id=uuid.uuid4(),
            owner_id=owner_id,
            kind=kind,
            key=key,
            local_date=local_date,
            created_at=now,
        )
        .on_conflict_do_nothing(constraint="proactive_posts_owner_key_uq")
        .returning(ProactivePost.id)
    )
    if post_id is None:
        return 0  # already posted (or a concurrent tick won)
    msg = chat.post_assistant_message(
        session, owner_id=owner_id, scope=scope, body=body, provider=PROVIDER, now=now
    )
    msg.ref_task_id = ref_task_id  # lets a ✅ tapback complete the task from the thread
    post = session.get(ProactivePost, post_id)
    assert post is not None
    post.message_id = msg.id
    session.flush()
    return 1


# ----------------------------------------------------------------------------- texts


def _open(t: Task) -> bool:
    return t.state in OPEN_STATES


def _when(t: Task, tz: str, today: date) -> str:
    if t.due_kind == "datetime" and t.due_at is not None:
        local = t.due_at.astimezone(zone(tz))
        clock = local.strftime("%I:%M %p").lstrip("0")
        if local.date() == today:
            return clock
        return f"{local.strftime('%a')} {clock}"
    if t.due_kind == "date" and t.due_date is not None:
        return (
            "today" if t.due_date == today else t.due_date.strftime("%a %b %d").replace(" 0", " ")
        )
    return ""


def _local_date(t: Task, tz: str) -> date | None:
    if t.due_kind == "datetime" and t.due_at is not None:
        return t.due_at.astimezone(zone(tz)).date()
    if t.due_kind == "date":
        return t.due_date
    return None


def _sort_key(t: Task) -> tuple[int, str]:
    if t.due_at is not None:
        return (0, t.due_at.isoformat())
    return (1, t.due_date.isoformat() if t.due_date else "9999")


def _list(tasks: list[Task], tz: str, today: date) -> str:
    shown = [
        f"“{t.title}”" + (f" ({w})" if (w := _when(t, tz, today)) and w != "today" else "")
        for t in tasks[:LIST_LIMIT]
    ]
    more = len(tasks) - LIST_LIMIT
    return "; ".join(shown) + (f"; and {more} more" if more > 0 else "")


def brief_text(tasks: list[Task], now: datetime, tz: str, today: date) -> str:
    open_tasks = [t for t in tasks if _open(t)]
    overdue = sorted(
        (t for t in open_tasks if is_overdue(due_of(t), now, tz, open_task=True)), key=_sort_key
    )
    over_ids = {t.id for t in overdue}
    due_today = sorted(
        (t for t in open_tasks if t.id not in over_ids and _local_date(t, tz) == today),
        key=_sort_key,
    )
    week = [
        t
        for t in open_tasks
        if t.id not in over_ids
        and (d := _local_date(t, tz)) is not None
        and today < d <= today + timedelta(days=7)
    ]
    lines = ["Good morning."]
    if not overdue and not due_today:
        lines.append("Nothing is due today and nothing is overdue.")
    if due_today:
        lines.append(f"Due today ({len(due_today)}): {_list(due_today, tz, today)}.")
    if overdue:
        lines.append(f"Overdue ({len(overdue)}): {_list(overdue, tz, today)}.")
    if week:
        lines.append(f"Coming up this week: {len(week)} more.")
    lines.append("Reply here to add, move or plan anything.")
    return "\n".join(lines)


def wrap_text(tasks: list[Task], now: datetime, tz: str, today: date) -> str:
    done = [
        t
        for t in tasks
        if t.completed_at is not None and t.completed_at.astimezone(zone(tz)).date() == today
    ]
    left = sorted(
        (t for t in tasks if _open(t) and (d := _local_date(t, tz)) is not None and d <= today),
        key=_sort_key,
    )
    lines = []
    if done:
        lines.append(f"Done today ({len(done)}): {_list(done, tz, today)}. Nice work.")
    else:
        lines.append("No tasks were marked done today.")
    if left:
        lines.append(f"Still open ({len(left)}): {_list(left, tz, today)}.")
        lines.append("Want to move any of these to tomorrow? Just say which.")
    else:
        lines.append("Nothing due is left open.")
    return "\n".join(lines)


def weekly_text(tasks: list[Task], now: datetime, tz: str, today: date) -> str:
    start = today - timedelta(days=6)
    done = [
        t
        for t in tasks
        if t.completed_at is not None
        and start <= t.completed_at.astimezone(zone(tz)).date() <= today
    ]
    open_tasks = [t for t in tasks if _open(t)]
    slipped = sorted(
        (t for t in open_tasks if is_overdue(due_of(t), now, tz, open_task=True)), key=_sort_key
    )
    ahead = sorted(
        (
            t
            for t in open_tasks
            if (d := _local_date(t, tz)) is not None and today < d <= today + timedelta(days=7)
        ),
        key=_sort_key,
    )
    lines = ["Your week in review."]
    lines.append(
        f"Done ({len(done)}): {_list(done, tz, today)}."
        if done
        else "Nothing was marked done this week."
    )
    if slipped:
        lines.append(f"Slipped ({len(slipped)}): {_list(slipped, tz, today)}.")
    if ahead:
        top = sorted(ahead, key=lambda t: (-t.priority, _sort_key(t)))[:3]
        lines.append(f"Next week: {len(ahead)} due. Start with {_list(top, tz, today)}.")
    else:
        lines.append("Nothing is due next week yet.")
    lines.append("Want to reschedule anything? Just say what and when.")
    return "\n".join(lines)


def _nudges(
    session: Session,
    owner_id: uuid.UUID,
    scope: DomainScope,
    tasks: list[Task],
    now: datetime,
    tz: str,
    today: date,
) -> int:
    sent = (
        session.scalar(
            select(func.count())
            .select_from(ProactivePost)
            .where(
                ProactivePost.owner_id == owner_id,
                ProactivePost.kind == "nudge",
                ProactivePost.local_date == today,
            )
        )
        or 0
    )
    n = 0
    due = sorted(
        (
            t
            for t in tasks
            if _open(t)
            and t.due_kind == "datetime"
            and t.due_at is not None
            and now - NUDGE_WINDOW <= t.due_at <= now - NUDGE_AFTER
        ),
        key=_sort_key,
    )
    for t in due:
        if sent + n >= NUDGE_DAILY_CAP:
            break
        assert t.due_at is not None
        clock = t.due_at.astimezone(zone(tz)).strftime("%I:%M %p").lstrip("0")
        body = (
            f"“{t.title}” was due at {clock}. Is it done, or should we find a new time? "
            "(React ✅ to mark it done.)"
        )
        n += _post(
            session,
            owner_id,
            scope,
            "nudge",
            f"nudge:{t.id}:{t.due_at.isoformat()}",
            today,
            now,
            body,
            ref_task_id=t.id,
        )
    return n
