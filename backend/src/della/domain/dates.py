"""Deadline representation and time-zone policy.

A deadline is exactly one of:
  * none
  * date      -- a calendar date, with an IANA zone or *floating* (zone=None -> owner's home zone
                 at evaluation time). Never converted to midnight UTC.
  * datetime  -- a UTC instant plus the original IANA zone.

Local wall-clock input policy (no offset supplied):
  * nonexistent (DST spring-forward gap)  -> rejected: `nonexistent_local_time`
  * ambiguous   (DST fall-back overlap)   -> rejected: `ambiguous_local_time`; client must send
                                             an explicit offset. We never guess which instant.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from della.core.errors import ValidationFailed

DueKind = Literal["none", "date", "datetime"]


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValidationFailed(f"Unknown IANA timezone: {name!r}", code="invalid_timezone") from exc


@dataclass(frozen=True)
class Due:
    kind: DueKind
    at: datetime | None = None  # UTC
    on: date | None = None
    timezone: str | None = None

    def __post_init__(self) -> None:
        if self.kind == "none" and (self.at or self.on or self.timezone):
            raise ValueError("none due must be empty")
        if self.kind == "date" and (self.on is None or self.at is not None):
            raise ValueError("date due needs `on` only")
        if self.kind == "datetime" and (
            self.at is None or self.on is not None or self.timezone is None
        ):
            raise ValueError("datetime due needs `at` and `timezone`")
        if self.at is not None and self.at.utcoffset() != timedelta(0):
            raise ValueError("`at` must be UTC")

    @property
    def floating(self) -> bool:
        return self.kind == "date" and self.timezone is None


NO_DUE = Due("none")


def resolve_local(naive: datetime, tz_name: str) -> datetime:
    """Interpret a wall-clock time in a zone, rejecting DST gaps and overlaps."""
    if naive.tzinfo is not None:
        raise ValueError("expected a naive datetime")
    tz = zone(tz_name)
    a = naive.replace(tzinfo=tz, fold=0)
    b = naive.replace(tzinfo=tz, fold=1)
    if a.utcoffset() != b.utcoffset():
        # Either a gap or an overlap. In a gap, round-tripping through UTC changes the wall time.
        back = a.astimezone(UTC).astimezone(tz).replace(tzinfo=None)
        if back != naive:
            raise ValidationFailed(
                f"{naive.isoformat()} does not exist in {tz_name} (DST change).",
                code="nonexistent_local_time",
            )
        raise ValidationFailed(
            f"{naive.isoformat()} occurs twice in {tz_name} (DST change); send an explicit offset.",
            code="ambiguous_local_time",
        )
    return a.astimezone(UTC)


def make_datetime_due(at: datetime, tz_name: str) -> Due:
    zone(tz_name)
    instant = resolve_local(at, tz_name) if at.tzinfo is None else at.astimezone(UTC)
    return Due("datetime", at=instant, timezone=tz_name)


def make_date_due(on: date, tz_name: str | None) -> Due:
    if tz_name is not None:
        zone(tz_name)
    return Due("date", on=on, timezone=tz_name)


def effective_zone(due: Due, home_tz: str) -> str:
    return due.timezone or home_tz


def local_today(now: datetime, tz_name: str) -> date:
    return now.astimezone(zone(tz_name)).date()


def is_overdue(due: Due, now: datetime, home_tz: str, *, open_task: bool) -> bool:
    """Computed, never stored. A date-only deadline is due through the end of that local day."""
    if not open_task or due.kind == "none":
        return False
    if due.kind == "datetime":
        assert due.at is not None
        return due.at < now
    assert due.on is not None
    return local_today(now, effective_zone(due, home_tz)) > due.on


def local_time_on(day: date, at: time, tz_name: str) -> datetime:
    """Reminder instants on a given local date. Gaps shift forward to the first valid instant;
    overlaps pick the earlier instant (fold=0). Used only for reminders, never for due dates."""
    tz = zone(tz_name)
    naive = datetime.combine(day, at)
    a = naive.replace(tzinfo=tz, fold=0)
    back = a.astimezone(UTC).astimezone(tz).replace(tzinfo=None)
    if back != naive:  # gap
        return (naive.replace(tzinfo=UTC) - (a.utcoffset() or timedelta(0))).astimezone(UTC)
    return a.astimezone(UTC)
