"""T08/T11/T12: deadline semantics and DST policy."""

from datetime import UTC, date, datetime

import pytest

from della.core.errors import ValidationFailed
from della.domain.dates import (
    is_overdue,
    local_time_on,
    make_date_due,
    make_datetime_due,
    resolve_local,
)

LA = "America/Los_Angeles"


def test_offset_datetime_normalizes_to_utc_and_keeps_zone() -> None:
    due = make_datetime_due(datetime.fromisoformat("2027-01-08T18:00:00-08:00"), LA)
    assert due.at == datetime(2027, 1, 9, 2, 0, tzinfo=UTC)
    assert due.timezone == LA


def test_naive_local_datetime_resolves_in_zone() -> None:
    due = make_datetime_due(datetime(2027, 7, 1, 9, 0), LA)
    assert due.at == datetime(2027, 7, 1, 16, 0, tzinfo=UTC)  # PDT, UTC-7


def test_date_only_stays_a_date() -> None:
    due = make_date_due(date(2027, 1, 8), LA)
    assert due.kind == "date" and due.on == date(2027, 1, 8) and due.at is None


def test_date_only_due_is_not_overdue_until_local_day_ends() -> None:
    due = make_date_due(date(2027, 1, 8), LA)
    # 23:30 local on the due date == 07:30 UTC the next day: still not overdue.
    assert not is_overdue(due, datetime(2027, 1, 9, 7, 30, tzinfo=UTC), LA, open_task=True)
    assert is_overdue(due, datetime(2027, 1, 9, 8, 1, tzinfo=UTC), LA, open_task=True)


def test_floating_date_uses_home_zone() -> None:
    due = make_date_due(date(2027, 1, 8), None)
    assert due.floating
    now = datetime(2027, 1, 9, 2, 0, tzinfo=UTC)  # Jan 9 in UTC, Jan 8 in LA, Jan 9 in Kolkata
    assert not is_overdue(due, now, LA, open_task=True)
    assert is_overdue(due, now, "Asia/Kolkata", open_task=True)


def test_completed_task_is_never_overdue() -> None:
    due = make_date_due(date(2020, 1, 1), LA)
    assert not is_overdue(due, datetime(2027, 1, 1, tzinfo=UTC), LA, open_task=False)


def test_dst_gap_is_rejected() -> None:
    with pytest.raises(ValidationFailed) as e:
        resolve_local(datetime(2027, 3, 14, 2, 30), LA)
    assert e.value.code == "nonexistent_local_time"


def test_dst_overlap_is_rejected_without_offset() -> None:
    with pytest.raises(ValidationFailed) as e:
        resolve_local(datetime(2027, 11, 7, 1, 30), LA)
    assert e.value.code == "ambiguous_local_time"


def test_dst_overlap_with_explicit_offset_preserves_instant() -> None:
    first = make_datetime_due(datetime.fromisoformat("2027-11-07T01:30:00-07:00"), LA)
    second = make_datetime_due(datetime.fromisoformat("2027-11-07T01:30:00-08:00"), LA)
    assert first.at is not None and second.at is not None
    assert (second.at - first.at).total_seconds() == 3600


def test_reminder_time_in_dst_gap_shifts_forward() -> None:
    from datetime import time

    instant = local_time_on(date(2027, 3, 14), time(2, 30), LA)
    assert instant == datetime(2027, 3, 14, 10, 30, tzinfo=UTC)  # 03:30 PDT


def test_unknown_timezone_rejected() -> None:
    with pytest.raises(ValidationFailed):
        make_date_due(date(2027, 1, 1), "Mars/Olympus")
