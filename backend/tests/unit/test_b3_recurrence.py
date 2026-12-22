"""Recurrence subset: pure next-occurrence math (no DB, no clock)."""

from __future__ import annotations

from datetime import date

import pytest

from della.core.errors import ValidationFailed
from della.domain.recurrence import describe, next_occurrence, validate


def chain(rec, first: date, n: int) -> list[date]:  # type: ignore[no-untyped-def]
    out, cur = [first], first
    for i in range(n - 1):
        nxt = next_occurrence(rec, cur, i, first)
        if nxt is None:
            break
        out.append(nxt)
        cur = nxt
    return out


def test_daily_every_two_days_with_count() -> None:
    r = validate("daily", 2, [], "last_day", 3, None, date(2027, 1, 5))
    assert chain(r, date(2027, 1, 5), 10) == [date(2027, 1, 5), date(2027, 1, 7), date(2027, 1, 9)]


def test_weekly_on_weekdays_every_other_week() -> None:
    first = date(2027, 1, 4)  # Monday
    r = validate("weekly", 2, [0, 2], "last_day", None, None, first)
    assert chain(r, first, 5) == [
        date(2027, 1, 4),
        date(2027, 1, 6),  # week 0: Mon, Wed
        date(2027, 1, 18),
        date(2027, 1, 20),  # week 2
        date(2027, 2, 1),
    ]


def test_monthly_day_31_last_day_vs_skip() -> None:
    first = date(2027, 1, 31)
    last = validate("monthly", 1, [], "last_day", None, None, first)
    assert chain(last, first, 4) == [
        date(2027, 1, 31),
        date(2027, 2, 28),
        date(2027, 3, 31),
        date(2027, 4, 30),
    ]
    skip = validate("monthly", 1, [], "skip", None, None, first)
    assert chain(skip, first, 3) == [date(2027, 1, 31), date(2027, 3, 31), date(2027, 5, 31)]
    assert "last day" in describe(last) and "skips" in describe(skip)


def test_until_stops_series() -> None:
    r = validate("weekly", 1, [], "last_day", None, date(2027, 1, 20), date(2027, 1, 5))
    assert chain(r, date(2027, 1, 5), 10) == [
        date(2027, 1, 5),
        date(2027, 1, 12),
        date(2027, 1, 19),
    ]


@pytest.mark.parametrize(
    ("freq", "interval", "weekdays", "count", "until"),
    [
        ("hourly", 1, [], None, None),
        ("daily", 0, [], None, None),
        ("daily", 1, [1], None, None),
        ("weekly", 1, [9], None, None),
        ("daily", 1, [], 0, None),
        ("daily", 1, [], None, date(2026, 1, 1)),
    ],
)
def test_invalid_rules_rejected(freq, interval, weekdays, count, until) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValidationFailed):
        validate(freq, interval, weekdays, "last_day", count, until, date(2027, 1, 5))
