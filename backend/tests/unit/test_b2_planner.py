"""Gate B2 pure planning and time tests (no DB, fixed clock): T04-T07, T15-T17, T25-T27, T33."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta

import pytest

from della.core.errors import ValidationFailed
from della.domain.dates import (
    Due,
    is_overdue,
    local_today,
    make_date_due,
    make_datetime_due,
    resolve_local,
)
from della.reminders.planner import PlanInput, QuietHours, plan
from della.reminders.policies import DEFAULTS
from della.reminders.schedule import Candidate, select_for_device

LA, IN = "America/Los_Angeles", "Asia/Kolkata"
POL = {p.slug: p for p in DEFAULTS}
NOW = datetime(2027, 1, 5, 17, 0, tzinfo=UTC)  # 09:00 LA
DUE = make_datetime_due(datetime.fromisoformat("2027-01-08T16:00:00-08:00"), LA)


def _plan(**kw):  # type: ignore[no-untyped-def]
    base = {"due": DUE, "priority": 2, "now": NOW, "home_tz": LA, "policy": POL["standard"]}
    return plan(PlanInput(**{**base, **kw}))


# ---------------------------------------------------------------- time (T04-T07)


def test_t04_spring_forward_gap_is_rejected() -> None:
    with pytest.raises(ValidationFailed) as e:
        resolve_local(datetime(2027, 3, 14, 2, 30), LA)
    assert e.value.code == "nonexistent_local_time"


def test_t05_fall_back_overlap_requires_explicit_offset() -> None:
    with pytest.raises(ValidationFailed) as e:
        resolve_local(datetime(2027, 11, 7, 1, 30), LA)
    assert e.value.code == "ambiguous_local_time"
    # With an explicit offset both instants are accepted and differ by an hour.
    first = make_datetime_due(datetime.fromisoformat("2027-11-07T01:30:00-07:00"), LA)
    second = make_datetime_due(datetime.fromisoformat("2027-11-07T01:30:00-08:00"), LA)
    assert second.at - first.at == timedelta(hours=1)  # type: ignore[operator]


def test_t05b_kolkata_has_no_dst_edge_cases() -> None:
    for naive in (datetime(2027, 3, 14, 2, 30), datetime(2027, 11, 7, 1, 30)):
        assert resolve_local(naive, IN).utcoffset() == timedelta(0)


def test_t06_same_instant_from_two_offsets_is_identical() -> None:
    a = make_datetime_due(datetime.fromisoformat("2027-01-08T16:00:00-08:00"), LA)
    b = make_datetime_due(datetime.fromisoformat("2027-01-09T05:30:00+05:30"), LA)
    assert a.at == b.at == datetime(2027, 1, 9, 0, 0, tzinfo=UTC)


def test_t07_unknown_zone_rejected() -> None:
    with pytest.raises(ValidationFailed) as e:
        make_datetime_due(datetime(2027, 1, 8, 16), "Mars/Olympus")
    assert e.value.code == "invalid_timezone"


def test_t03_t13_date_only_keeps_calendar_date_across_zones() -> None:
    due = make_date_due(date(2027, 1, 8), LA)
    # 23:30 on Jan 8 in LA is already Jan 9 in Kolkata and UTC: still not overdue (LA zone rules).
    late_la = datetime(2027, 1, 9, 7, 30, tzinfo=UTC)
    assert local_today(late_la, IN) == date(2027, 1, 9)
    assert not is_overdue(due, late_la, IN, open_task=True)
    # The next LA calendar day it is overdue, whatever the phone's zone.
    assert is_overdue(due, datetime(2027, 1, 9, 8, 0, 1, tzinfo=UTC), IN, open_task=True)


# ---------------------------------------------------------------- planning (T15-T17)


def test_t15_standard_policy_offsets_exact() -> None:
    p = _plan()
    assert [(i.kind, i.offset_minutes, i.fire_at) for i in p.items] == [
        ("deadline_offset", 1440, datetime(2027, 1, 8, 0, 0, tzinfo=UTC)),
        ("deadline_offset", 60, datetime(2027, 1, 8, 23, 0, tzinfo=UTC)),
    ]


def test_t16_past_offsets_skipped_not_burst() -> None:
    late = DUE.at - timedelta(minutes=50)  # type: ignore[operator]
    p = _plan(now=late, policy=POL["high_attention"])
    assert [i.offset_minutes for i in p.items if i.stage == 0] == [30]
    assert {s["reason"] for s in p.skipped} == {"in_past"}
    assert len(p.skipped) == 3  # 2 days, 1 day, 2 hours: reported, never replayed


def test_t17_date_only_reminder_is_separate_from_due_date() -> None:
    due = make_date_due(date(2027, 1, 8), LA)
    none = _plan(due=due, policy=POL["date_only_none"])
    assert none.items == []
    morning = _plan(due=due, policy=POL["date_only_morning"])
    assert [i.fire_at for i in morning.items] == [datetime(2027, 1, 8, 17, 0, tzinfo=UTC)]
    assert due.on == date(2027, 1, 8) and due.at is None


def test_t14_manual_reminder_without_due() -> None:
    at = NOW + timedelta(hours=3)
    p = _plan(due=Due("none"), remind_at=at, policy=None)
    assert [(i.kind, i.fire_at) for i in p.items] == [("manual", at)]


# ---------------------------------------------------------------- quiet hours (T25)


QUIET = QuietHours(True, time(22, 0), time(8, 0), LA, "defer", "defer")


def test_t25_quiet_hours_cross_midnight_and_boundaries() -> None:
    at = lambda h, m=0: datetime(2027, 1, 6, h, m) - timedelta(hours=-8)  # noqa: E731  LA -> UTC
    at_utc = lambda h, m=0: at(h, m).replace(tzinfo=UTC)  # noqa: E731
    assert QUIET.contains(at_utc(23))
    assert QUIET.contains(at_utc(2))
    assert QUIET.contains(at_utc(22, 0))  # start inclusive
    assert not QUIET.contains(at_utc(8, 0))  # end exclusive
    assert not QUIET.contains(at_utc(12))
    # Deferral of 23:00 lands on 08:00 next local day.
    assert QUIET.window_end_after(at_utc(23)) == datetime(2027, 1, 7, 16, 0, tzinfo=UTC)


def test_t25b_quiet_defer_suppress_and_high_priority_allow() -> None:
    # Deadline 07:00 LA Jan 9 -> 1 day before (07:00 Jan 8) is quiet -> deferred to 08:00 Jan 8;
    # 1 hour before (06:00 Jan 9) would defer past the deadline -> dropped.
    due = make_datetime_due(datetime.fromisoformat("2027-01-09T07:00:00-08:00"), LA)
    p = _plan(due=due, quiet=QUIET)
    assert [i.fire_at for i in p.items] == [datetime(2027, 1, 8, 16, 0, tzinfo=UTC)]
    assert "quiet_hours_until_after_deadline" in {s["reason"] for s in p.skipped}
    sup = _plan(due=due, quiet=QuietHours(True, time(22), time(8), LA, "suppress", "defer"))
    assert sup.items == []
    allow = QuietHours(True, time(22), time(8), LA, "defer", "allow")
    high = _plan(due=due, quiet=allow, priority=3)
    assert len(high.items) == 2


def test_t25c_quiet_hours_follow_configured_zone_during_travel() -> None:
    # Quiet hours pinned to LA: a reminder at 23:00 Kolkata (09:30 LA) is NOT in quiet hours.
    k = datetime(2027, 1, 6, 17, 30, tzinfo=UTC)  # 23:00 IST, 09:30 PST
    assert not QUIET.contains(k)
    assert QuietHours(True, time(22), time(8), IN).contains(k)


# ---------------------------------------------------------------- escalation and caps (T26/T27)


def test_t26_escalation_at_most_one_per_reminder_and_before_deadline() -> None:
    p = _plan(policy=POL["high_attention"])
    parents = [i for i in p.items if i.stage == 0]
    escs = [i for i in p.items if i.stage == 1]
    assert len(parents) == 4 and len(escs) == 4
    for e in escs:
        parent = p.items[e.parent_index]  # type: ignore[index]
        assert e.fire_at - parent.fire_at == timedelta(minutes=15)
        assert e.fire_at < DUE.at  # type: ignore[operator]
    off = _plan(policy=POL["high_attention"], escalation_enabled=False)
    assert all(i.stage == 0 for i in off.items)


def test_t27_per_task_daily_cap() -> None:
    p = _plan(policy=POL["high_attention"], max_per_task_per_day=2)
    per_day: dict[date, int] = {}
    for i in p.items:
        d = local_today(i.fire_at, LA)
        per_day[d] = per_day.get(d, 0) + 1
    assert max(per_day.values()) <= 2
    assert any(s["reason"] == "task_daily_cap" for s in p.skipped)
    # An escalation never survives without its parent.
    kept = {id(x) for x in p.items}
    for e in p.items:
        if e.parent_index is not None:
            assert id(p.items[e.parent_index]) in kept


# ---------------------------------------------------------------- device subset (T33)


def test_t33_device_subset_respects_cap_reserve_and_order() -> None:
    base = NOW
    normal = [Candidate(base + timedelta(hours=i), 2, uuid.UUID(int=i + 1)) for i in range(10)]
    distant_high = [
        Candidate(base + timedelta(days=10 + i), 4, uuid.UUID(int=100 + i)) for i in range(3)
    ]
    picked = select_for_device(normal + distant_high, cap=6, reserve=2)
    ids = [c.id.int for c in picked]
    assert len(picked) == 6
    assert ids[:4] == [1, 2, 3, 4]  # near-term items are not starved
    assert 100 in ids and 101 in ids  # reserve holds high-priority capacity
    assert picked == sorted(picked, key=lambda c: c.fire_at)
    # Deterministic: same input in any order -> same output.
    assert select_for_device(list(reversed(normal + distant_high)), 6, 2) == picked
    # Tie-break on UUID when instants and priority match.
    tie = [Candidate(base, 2, uuid.UUID(int=9)), Candidate(base, 2, uuid.UUID(int=3))]
    assert [c.id.int for c in select_for_device(tie, 1, 0)] == [3]
