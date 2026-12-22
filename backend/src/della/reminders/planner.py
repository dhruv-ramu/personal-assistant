"""Pure reminder planning: (deadline, policy, preferences, clock) -> reminder instants.

No database, no wall clock: every input is explicit so tests are deterministic.

Rules (docs/decisions/ADR-0003-reminders-and-local-notifications.md):
* timed deadline: one reminder per policy offset (`due.at - offset`). Offsets already in the past
  are skipped and reported; they are never replayed as a catch-up burst.
* date-only deadline: only if the chosen date-only policy has a notification time; that time is a
  notification time on the due date in the deadline's zone. The due date itself never changes.
* manual `remind_at`: one reminder at that instant (works without any deadline).
* quiet hours (wall-clock window in an IANA zone, may cross midnight): `defer` moves a reminder to
  the end of the window, `suppress` drops it; `high` priority may be configured to `allow`.
  A deferral that would land at/after a timed deadline is dropped instead.
* escalation: at most one follow-up per reminder (policy `max_escalations` <= 1), `delay` minutes
  later, only before the deadline and never inside quiet hours. It is cancelled when the parent
  is acknowledged, snoozed or the task changes.
* per-task daily cap, counted per local day in the owner's zone.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Any

from della.domain.dates import Due, effective_zone, local_time_on, zone
from della.reminders.policies import HIGH_PRIORITY, PolicySpec


def parse_hhmm(value: str) -> time:
    hh, mm = value.split(":")
    return time(int(hh), int(mm))


@dataclass(frozen=True)
class QuietHours:
    enabled: bool = False
    start: time = time(22, 0)
    end: time = time(8, 0)
    timezone: str = "UTC"
    action: str = "defer"  # defer | suppress
    high_priority_action: str = "defer"  # defer | allow

    def contains(self, instant: datetime) -> bool:
        if not self.enabled or self.start == self.end:
            return False
        t = instant.astimezone(zone(self.timezone)).time()
        if self.start < self.end:
            return self.start <= t < self.end
        return t >= self.start or t < self.end  # window crosses midnight

    def window_end_after(self, instant: datetime) -> datetime:
        local = instant.astimezone(zone(self.timezone))
        day = local.date()
        if local.time() >= self.end:  # (crossing-midnight window, evening part) -> next morning
            day = day + timedelta(days=1)
        return local_time_on(day, self.end, self.timezone)


@dataclass(frozen=True)
class Planned:
    fire_at: datetime
    kind: str  # deadline_offset | date_only | manual | escalation
    offset_minutes: int | None
    stage: int = 0
    parent_index: int | None = None  # escalation -> index of its parent in Plan.items


@dataclass
class Plan:
    items: list[Planned] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class PlanInput:
    due: Due
    priority: int
    now: datetime
    home_tz: str
    policy: PolicySpec | None
    remind_at: datetime | None = None
    quiet: QuietHours = QuietHours()
    escalation_enabled: bool = True
    max_per_task_per_day: int = 6


def _iso(d: datetime) -> str:
    return d.isoformat().replace("+00:00", "Z")


def plan(inp: PlanInput) -> Plan:
    out = Plan()
    candidates: list[Planned] = []
    policy = inp.policy

    if inp.due.kind == "datetime" and policy is not None and policy.applies_to == "timed":
        assert inp.due.at is not None
        for off in policy.offsets_minutes:
            candidates.append(Planned(inp.due.at - timedelta(minutes=off), "deadline_offset", off))
    elif inp.due.kind == "date" and policy is not None and policy.date_only_time:
        assert inp.due.on is not None
        tz = effective_zone(inp.due, inp.home_tz)
        candidates.append(
            Planned(
                local_time_on(inp.due.on, parse_hhmm(policy.date_only_time), tz), "date_only", None
            )
        )
    if inp.remind_at is not None:
        candidates.append(Planned(inp.remind_at, "manual", None))

    deadline = inp.due.at if inp.due.kind == "datetime" else None
    allow_in_quiet = inp.priority >= HIGH_PRIORITY and inp.quiet.high_priority_action == "allow"
    kept: list[Planned] = []
    seen: set[datetime] = set()
    for c in sorted(candidates, key=lambda p: (p.fire_at, p.kind)):
        fire = c.fire_at
        if fire <= inp.now:
            out.skipped.append(
                {
                    "kind": c.kind,
                    "offset_minutes": c.offset_minutes,
                    "fire_at": _iso(fire),
                    "reason": "in_past",
                }
            )
            continue
        if inp.quiet.contains(fire) and not allow_in_quiet:
            if inp.quiet.action == "suppress":
                out.skipped.append(
                    {
                        "kind": c.kind,
                        "offset_minutes": c.offset_minutes,
                        "fire_at": _iso(fire),
                        "reason": "quiet_hours_suppressed",
                    }
                )
                continue
            moved = inp.quiet.window_end_after(fire)
            if deadline is not None and moved >= deadline and c.kind != "manual":
                out.skipped.append(
                    {
                        "kind": c.kind,
                        "offset_minutes": c.offset_minutes,
                        "fire_at": _iso(fire),
                        "reason": "quiet_hours_until_after_deadline",
                    }
                )
                continue
            fire = moved
        if fire in seen:  # two offsets deferred to the same instant: keep one
            out.skipped.append(
                {
                    "kind": c.kind,
                    "offset_minutes": c.offset_minutes,
                    "fire_at": _iso(fire),
                    "reason": "duplicate_instant",
                }
            )
            continue
        seen.add(fire)
        kept.append(Planned(fire, c.kind, c.offset_minutes))

    items: list[Planned] = []
    for p in kept:
        items.append(p)
        if (
            p.kind == "deadline_offset"
            and policy is not None
            and policy.escalate
            and policy.max_escalations >= 1
            and inp.escalation_enabled
        ):
            esc = p.fire_at + timedelta(minutes=policy.escalation_delay_minutes)
            if deadline is not None and esc >= deadline:
                continue
            if inp.quiet.contains(esc) and not allow_in_quiet:
                continue
            items.append(Planned(esc, "escalation", p.offset_minutes, 1, len(items) - 1))

    # Per-task daily cap (owner's local day). Parents are counted before their escalations.
    per_day: dict[Any, int] = {}
    final: list[Planned] = []
    index_map: dict[int, int] = {}
    for i, p in enumerate(items):
        day = p.fire_at.astimezone(zone(inp.home_tz)).date()
        if p.parent_index is not None and p.parent_index not in index_map:
            continue  # parent was capped
        if per_day.get(day, 0) >= inp.max_per_task_per_day:
            out.skipped.append(
                {
                    "kind": p.kind,
                    "offset_minutes": p.offset_minutes,
                    "fire_at": _iso(p.fire_at),
                    "reason": "task_daily_cap",
                }
            )
            continue
        per_day[day] = per_day.get(day, 0) + 1
        index_map[i] = len(final)
        parent = index_map[p.parent_index] if p.parent_index is not None else None
        final.append(Planned(p.fire_at, p.kind, p.offset_minutes, p.stage, parent))
    out.items = final
    return out
