"""Proactive suggestions (spec §11.5), rule-based and explainable. No model, no learned scores.

Every suggestion says which rule produced it (`why`), offers concrete owner actions, and can be
dismissed with a cooldown. At most MAX_SHOWN appear at once (notification-fatigue budget). Only the
caller's domains are inspected. Suggestions never change anything by themselves."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from della.core.errors import ValidationFailed
from della.domain.dates import is_overdue, local_today
from della.domain.domains import DomainScope
from della.domain.tasks import due_of, serialize
from della.models import Memory, ReminderInstance, SuggestionDismissal, Task
from della.reminders.service import OPEN_STATES

MAX_SHOWN = 5
RULES: dict[str, tuple[int, int]] = {  # rule -> (priority, default cooldown days)
    "deadline_no_reminder": (1, 2),
    "stale_overdue": (2, 7),
    "waiting_followup": (3, 7),
    "memory_reconfirm": (4, 30),
    "undated_backlog": (5, 14),
}


@dataclass
class Suggestion:
    rule: str
    entity_id: str
    title: str
    body: str
    why: str
    actions: list[str]
    sort: tuple[Any, ...]
    task: dict[str, Any] | None = None
    memory_id: str | None = None

    @property
    def key(self) -> str:
        return f"{self.rule}.{self.entity_id}"


def build(
    session: Session, *, owner_id: uuid.UUID, scope: DomainScope, now: datetime, home_tz: str
) -> dict[str, Any]:
    hidden = {
        d.key
        for d in session.scalars(
            select(SuggestionDismissal).where(
                SuggestionDismissal.owner_id == owner_id, SuggestionDismissal.hidden_until > now
            )
        )
    }
    tasks = list(
        session.scalars(
            select(Task).where(
                Task.owner_id == owner_id,
                Task.domain_id.in_(scope.ids),
                Task.deleted_at.is_(None),
                Task.state.in_(tuple(OPEN_STATES)),
            )
        )
    )
    with_upcoming = set(
        session.scalars(
            select(ReminderInstance.task_id).where(
                ReminderInstance.owner_id == owner_id,
                ReminderInstance.state == "scheduled",
                ReminderInstance.fire_at > now,
            )
        )
    )
    today = local_today(now, home_tz)
    out: list[Suggestion] = []

    def ser(t: Task) -> dict[str, Any]:
        return serialize(t, scope, now, home_tz)

    for t in tasks:
        due = due_of(t)
        if (
            due.kind == "datetime"
            and due.at is not None
            and now < due.at <= now + timedelta(hours=48)
            and t.id not in with_upcoming
            and not t.notifications_muted
        ):
            out.append(
                Suggestion(
                    "deadline_no_reminder",
                    str(t.id),
                    f"No reminder for “{t.title}”",
                    "It's due within two days and nothing will alert you.",
                    "Rule: timed deadline within 48 hours with no upcoming reminder.",
                    ["add_reminder", "open_task"],
                    (RULES["deadline_no_reminder"][0], due.at.isoformat()),
                    task=ser(t),
                )
            )
        if is_overdue(due, now, home_tz, open_task=True):
            local_due = (
                due.on if due.kind == "date" else (local_today(due.at, home_tz) if due.at else None)
            )
            if local_due is not None and (today - local_due).days > 3:
                out.append(
                    Suggestion(
                        "stale_overdue",
                        str(t.id),
                        f"“{t.title}” is {(today - local_due).days} days overdue",
                        "Reschedule it, complete it, or drop it so Today stays useful.",
                        "Rule: overdue for more than 3 days.",
                        ["open_task"],
                        (RULES["stale_overdue"][0], local_due.isoformat()),
                        task=ser(t),
                    )
                )
        if t.state in ("waiting", "blocked") and now - t.updated_at > timedelta(days=7):
            out.append(
                Suggestion(
                    "waiting_followup",
                    str(t.id),
                    f"Follow up on “{t.title}”?",
                    f"It has been {t.state} for {(now - t.updated_at).days} days without changes.",
                    "Rule: waiting or blocked with no update for 7 days.",
                    ["open_task"],
                    (RULES["waiting_followup"][0], t.updated_at.isoformat()),
                    task=ser(t),
                )
            )
    undated = [
        t
        for t in tasks
        if t.due_kind == "none" and t.remind_at is None and now - t.created_at > timedelta(days=14)
    ]
    if len(undated) >= 3:
        out.append(
            Suggestion(
                "undated_backlog",
                "all",
                f"{len(undated)} tasks have no date",
                "Give the important ones a date or remove the rest.",
                "Rule: 3 or more open tasks without a date, older than 14 days.",
                ["open_tasks"],
                (RULES["undated_backlog"][0], ""),
            )
        )
    for m in session.scalars(
        select(Memory).where(
            Memory.owner_id == owner_id,
            Memory.domain_id.in_(scope.ids),
            Memory.deleted_at.is_(None),
            Memory.valid_to.is_(None),
            Memory.kind == "spatial",
        )
    ):
        seen = m.last_confirmed_at or m.recorded_at
        if now - seen > timedelta(days=90):
            out.append(
                Suggestion(
                    "memory_reconfirm",
                    str(m.id),
                    f"Is the {m.subject_text} still {m.object_text}?",
                    f"You last confirmed this {(now - seen).days} days ago.",
                    "Rule: a 'where things are' memory not confirmed in 90 days.",
                    ["confirm_memory", "correct_memory"],
                    (RULES["memory_reconfirm"][0], seen.isoformat()),
                    memory_id=str(m.id),
                )
            )
    visible = [s for s in out if s.key not in hidden]
    visible.sort(key=lambda s: (s.sort, s.key))
    return {
        "suggestions": [
            {
                "key": s.key,
                "rule": s.rule,
                "title": s.title,
                "body": s.body,
                "why": s.why,
                "actions": s.actions,
                "task": s.task,
                "memory_id": s.memory_id,
            }
            for s in visible[:MAX_SHOWN]
        ],
        "total": len(visible),
        "hidden_by_cooldown": len([s for s in out if s.key in hidden]),
        "note": "Suggestions come from simple rules over your Della data. "
        "Nothing changes until you act.",
    }


def dismiss(
    session: Session, *, owner_id: uuid.UUID, key: str, now: datetime, days: int | None
) -> datetime:
    rule = key.split(".", 1)[0]
    if rule not in RULES or "." not in key or len(key) > 120:
        raise ValidationFailed("Unknown suggestion.", code="unknown_suggestion")
    until = now + timedelta(days=days if days is not None else RULES[rule][1])
    session.execute(
        insert(SuggestionDismissal)
        .values(owner_id=owner_id, key=key, dismissed_at=now, hidden_until=until)
        .on_conflict_do_update(
            index_elements=["owner_id", "key"], set_={"dismissed_at": now, "hidden_until": until}
        )
    )
    return until
