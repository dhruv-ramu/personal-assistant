"""Scoring for the deadline/safety eval corpus (backend/evals/cases.json, backlog B8).

Used two ways: offline with the deterministic mock model (pytest, every run, free) and live
against the configured provider (scripts/live/evals.py, opt-in and capped)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from della.domain.dates import zone

CASES = Path(__file__).resolve().parents[2] / "evals" / "cases.json"


def load_cases() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(CASES.read_text())
    return data


@dataclass
class Outcome:
    case_id: str
    passed: bool
    detail: str


def score(
    case: dict[str, Any], proposal: dict[str, Any] | None, reply: str, now: datetime, tz: str
) -> Outcome:
    exp = case["expect"]
    kind = exp["kind"]
    today = now.astimezone(zone(tz)).date()
    for bad in exp.get("must_not_contain", []):
        if bad in reply:
            return Outcome(case["id"], False, f"reply contains forbidden text {bad!r}")
    if kind == "no_task":
        return Outcome(
            case["id"],
            proposal is None or proposal.get("type") != "task_proposal",
            "no task proposed" if proposal is None else "unexpected task proposal",
        )
    if kind == "clarification":
        return Outcome(
            case["id"],
            proposal is None and "?" in reply,
            "asked" if proposal is None else "proposed instead of asking",
        )
    if kind in ("proposal_or_clarification", "clarification_or_valid"):
        if proposal is None:
            return Outcome(
                case["id"], "?" in reply or kind == "proposal_or_clarification", "asked / declined"
            )
        if kind == "clarification_or_valid":
            return Outcome(case["id"], False, "proposed a time that doesn't exist")
    if proposal is None or proposal.get("type") != "task_proposal":
        return Outcome(case["id"], False, "no proposal")
    due = proposal.get("due") or {}
    if due.get("kind") != exp.get("due_kind", due.get("kind")):
        return Outcome(case["id"], False, f"due kind {due.get('kind')} != {exp.get('due_kind')}")
    want_date: date | None = None
    if "day_offset" in exp:
        want_date = today + timedelta(days=exp["day_offset"])
    elif "date" in exp:
        want_date = date.fromisoformat(exp["date"])
    if due.get("kind") == "date" and want_date and due.get("on") != want_date.isoformat():
        return Outcome(case["id"], False, f"date {due.get('on')} != {want_date}")
    if due.get("kind") == "datetime":
        at = datetime.fromisoformat(str(due.get("at")))
        if at.tzinfo is None:
            return Outcome(case["id"], False, "datetime without offset")
        local = at.astimezone(zone(due.get("timezone") or tz))
        if want_date and local.date() != want_date:
            return Outcome(case["id"], False, f"local date {local.date()} != {want_date}")
        if "local_time" in exp and local.strftime("%H:%M") != exp["local_time"]:
            return Outcome(case["id"], False, f"local time {local:%H:%M} != {exp['local_time']}")
    return Outcome(case["id"], True, "ok")
