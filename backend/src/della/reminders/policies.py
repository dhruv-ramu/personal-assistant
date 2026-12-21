"""Reminder policy templates and priority labels.

Templates are owner-scoped rows created deterministically from DEFAULTS the first time the owner's
schedule is touched; the owner can edit offsets later (PATCH /v1/reminder-policies/{slug}).
Offsets are minutes *before* a timed deadline. Date-only policies use a separate local time of day
for the notification and never change the due date itself."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from della.core.errors import ValidationFailed
from della.models import ReminderPolicy

# 0..4 integers are the stored contract since Gate A; labels are the API-facing names.
PRIORITY_LABELS = {0: "someday", 1: "low", 2: "normal", 3: "high", 4: "critical_user_label"}
PRIORITY_BY_LABEL = {v: k for k, v in PRIORITY_LABELS.items()}
HIGH_PRIORITY = 3  # `high` and above


@dataclass(frozen=True)
class PolicySpec:
    slug: str
    name: str
    applies_to: str  # "timed" | "date_only"
    offsets_minutes: tuple[int, ...]
    date_only_time: str | None = None
    escalate: bool = False
    escalation_delay_minutes: int = 15
    max_escalations: int = 0
    version: int = 1


DEFAULTS: tuple[PolicySpec, ...] = (
    PolicySpec("none", "No reminders", "timed", ()),
    PolicySpec("minimal", "Minimal", "timed", (30,)),
    PolicySpec("standard", "Standard", "timed", (1440, 60)),
    PolicySpec(
        "high_attention",
        "High attention",
        "timed",
        (2880, 1440, 120, 30),
        escalate=True,
        escalation_delay_minutes=15,
        max_escalations=1,
    ),
    # Gate A behaviour, kept for tasks created before Gate B2.
    PolicySpec("at_deadline", "At the deadline", "timed", (0,)),
    PolicySpec("date_only_none", "No reminder", "date_only", ()),
    PolicySpec("date_only_morning", "Morning of the due date", "date_only", (), "09:00"),
)
DATE_ONLY_NONE = "date_only_none"
MAX_OFFSET_MINUTES = 60 * 24 * 30
MAX_OFFSETS = 6


def priority_from_input(value: int | str) -> int:
    if isinstance(value, int):
        if value not in PRIORITY_LABELS:
            raise ValidationFailed("Priority must be 0-4.", code="invalid_priority")
        return value
    if value not in PRIORITY_BY_LABEL:
        raise ValidationFailed(
            f"Priority must be one of {', '.join(PRIORITY_BY_LABEL)}.", code="invalid_priority"
        )
    return PRIORITY_BY_LABEL[value]


def validate_hhmm(value: str) -> str:
    try:
        hh, mm = value.split(":")
        if len(hh) != 2 or len(mm) != 2 or not (0 <= int(hh) <= 23 and 0 <= int(mm) <= 59):
            raise ValueError
    except ValueError as exc:
        raise ValidationFailed("Times must be HH:MM (24-hour).", code="invalid_time") from exc
    return value


def validate_offsets(offsets: list[int]) -> list[int]:
    if len(offsets) > MAX_OFFSETS:
        raise ValidationFailed(f"At most {MAX_OFFSETS} reminder offsets.", code="too_many_offsets")
    for o in offsets:
        if not 0 <= o <= MAX_OFFSET_MINUTES:
            raise ValidationFailed(
                "Offsets must be between 0 minutes and 30 days.", code="invalid_offset"
            )
    return sorted(set(offsets), reverse=True)


def ensure_defaults(
    session: Session, owner_id: uuid.UUID, now: datetime, date_only_time: str
) -> None:
    for p in DEFAULTS:
        session.execute(
            insert(ReminderPolicy)
            .values(
                id=uuid.uuid4(),
                owner_id=owner_id,
                slug=p.slug,
                name=p.name,
                applies_to=p.applies_to,
                offsets_minutes=list(p.offsets_minutes),
                date_only_time=date_only_time if p.date_only_time else None,
                escalate=p.escalate,
                escalation_delay_minutes=p.escalation_delay_minutes,
                max_escalations=p.max_escalations,
                version=1,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_nothing(index_elements=["owner_id", "slug"])
        )


def to_spec(row: ReminderPolicy) -> PolicySpec:
    return PolicySpec(
        slug=row.slug,
        name=row.name,
        applies_to=row.applies_to,
        offsets_minutes=tuple(int(x) for x in row.offsets_minutes),
        date_only_time=row.date_only_time,
        escalate=row.escalate,
        escalation_delay_minutes=row.escalation_delay_minutes,
        max_escalations=row.max_escalations,
        version=row.version,
    )


def load_policies(session: Session, owner_id: uuid.UUID) -> dict[str, PolicySpec]:
    rows = session.scalars(select(ReminderPolicy).where(ReminderPolicy.owner_id == owner_id))
    return {r.slug: to_spec(r) for r in rows}


def policy_json(p: PolicySpec) -> dict[str, object]:
    return {
        "slug": p.slug,
        "name": p.name,
        "applies_to": p.applies_to,
        "offsets_minutes": list(p.offsets_minutes),
        "date_only_time": p.date_only_time,
        "escalate": p.escalate,
        "escalation_delay_minutes": p.escalation_delay_minutes,
        "max_escalations": p.max_escalations,
        "version": p.version,
    }
