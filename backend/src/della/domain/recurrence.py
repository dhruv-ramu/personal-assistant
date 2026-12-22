"""Recurrence subset (ADR-0004). Pure functions, no database, no wall clock.

Supported: daily / weekly (optional weekdays) / monthly-by-day, every N (1-12), optional end by
total `count` or `until` date. Not supported: arbitrary RRULE. Only the *next* occurrence is ever
materialized, when the current one is completed, so nothing unbounded is generated.

Monthly on a day the month lacks (e.g. 31st in April): `month_day_rule`
  * "last_day" (default) -> the month's last day
  * "skip"               -> that month has no occurrence
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

from della.core.errors import ValidationFailed

Freq = Literal["daily", "weekly", "monthly"]
MAX_INTERVAL = 12
MAX_COUNT = 1000
BAD = "invalid_recurrence"


@dataclass(frozen=True)
class Recurrence:
    freq: Freq
    interval: int = 1
    weekdays: tuple[int, ...] = ()  # 0=Mon .. 6=Sun (weekly only)
    month_day: int | None = None  # monthly: the series' day of month (from the first due date)
    month_day_rule: Literal["last_day", "skip"] = "last_day"
    count: int | None = None  # total occurrences including the first
    until: date | None = None
    start: date | None = None  # the series' first occurrence date (anchor)

    def to_json(self) -> dict[str, Any]:
        return {
            "freq": self.freq,
            "interval": self.interval,
            "weekdays": list(self.weekdays),
            "month_day": self.month_day,
            "month_day_rule": self.month_day_rule,
            "count": self.count,
            "until": self.until.isoformat() if self.until else None,
            "start": self.start.isoformat() if self.start else None,
        }

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> Recurrence:
        return cls(
            freq=d["freq"],
            interval=int(d.get("interval") or 1),
            weekdays=tuple(int(x) for x in d.get("weekdays") or ()),
            month_day=d.get("month_day"),
            month_day_rule=d.get("month_day_rule") or "last_day",
            count=d.get("count"),
            until=date.fromisoformat(d["until"]) if d.get("until") else None,
            start=date.fromisoformat(d["start"]) if d.get("start") else None,
        )


def validate(
    freq: str,
    interval: int,
    weekdays: list[int],
    month_day_rule: str,
    count: int | None,
    until: date | None,
    first: date,
) -> Recurrence:
    if freq not in ("daily", "weekly", "monthly"):
        raise ValidationFailed("Repeat must be daily, weekly or monthly.", code=BAD)
    if not 1 <= interval <= MAX_INTERVAL:
        raise ValidationFailed(f"Repeat interval must be 1-{MAX_INTERVAL}.", code=BAD)
    if any(not 0 <= w <= 6 for w in weekdays) or (weekdays and freq != "weekly"):
        raise ValidationFailed("Weekdays apply to weekly repeats only.", code=BAD)
    if month_day_rule not in ("last_day", "skip"):
        raise ValidationFailed("month_day_rule must be last_day or skip.", code=BAD)
    if count is not None and not 1 <= count <= MAX_COUNT:
        raise ValidationFailed(f"Repeat count must be 1-{MAX_COUNT}.", code=BAD)
    if until is not None and until < first:
        raise ValidationFailed("Repeat end date is before the first due date.", code=BAD)
    return Recurrence(
        freq=freq,  # type: ignore[arg-type]
        interval=interval,
        weekdays=tuple(sorted(set(weekdays))),
        month_day=first.day if freq == "monthly" else None,
        month_day_rule=month_day_rule,  # type: ignore[arg-type]
        count=count,
        until=until,
        start=first,
    )


def _add_months(d: date, months: int) -> tuple[int, int]:
    m = d.month - 1 + months
    return d.year + m // 12, m % 12 + 1


def next_occurrence(rec: Recurrence, current: date, index: int, first: date) -> date | None:
    """Date of occurrence `index + 1` given occurrence `index` falls on `current`.
    `first` is the series' first occurrence (anchor for weekly intervals)."""
    if rec.count is not None and index + 1 >= rec.count:
        return None
    nxt: date | None
    if rec.freq == "daily":
        nxt = current + timedelta(days=rec.interval)
    elif rec.freq == "weekly":
        if not rec.weekdays:
            nxt = current + timedelta(weeks=rec.interval)
        else:
            anchor_week = first - timedelta(days=first.weekday())
            nxt = None
            for step in range(1, 7 * rec.interval + 8):
                cand = current + timedelta(days=step)
                week = ((cand - timedelta(days=cand.weekday())) - anchor_week).days // 7
                if cand.weekday() in rec.weekdays and week % rec.interval == 0:
                    nxt = cand
                    break
    else:
        day = rec.month_day or first.day
        nxt = None
        for k in range(1, 12 * rec.interval + 1):
            if k % rec.interval:
                continue
            y, m = _add_months(current.replace(day=1), k)
            last = calendar.monthrange(y, m)[1]
            if day <= last:
                nxt = date(y, m, day)
                break
            if rec.month_day_rule == "last_day":
                nxt = date(y, m, last)
                break
    if nxt is None or (rec.until is not None and nxt > rec.until):
        return None
    return nxt


def describe(rec: Recurrence) -> str:
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    every = "" if rec.interval == 1 else f" every {rec.interval}"
    if rec.freq == "daily":
        base = "Daily" if rec.interval == 1 else f"Every {rec.interval} days"
    elif rec.freq == "weekly":
        base = ("Weekly" if rec.interval == 1 else f"Every {rec.interval} weeks") + (
            " on " + ", ".join(names[w] for w in rec.weekdays) if rec.weekdays else ""
        )
    else:
        base = f"Monthly{every} on day {rec.month_day}" + (
            " (last day if shorter)"
            if rec.month_day_rule == "last_day"
            else " (skips short months)"
        )
    if rec.count:
        base += f", {rec.count} times"
    if rec.until:
        base += f", until {rec.until.isoformat()}"
    return base
