"""Validate untrusted model proposals into the Gate A proposal contracts. Invalid, ambiguous or
low-confidence proposals are dropped (the reply text still stands); nothing is ever executed."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import ValidationError

from della.core.errors import ValidationFailed
from della.domain.dates import zone
from della.llm.contracts import MemoryProposal, TaskProposal


def validate(payload: dict[str, Any], summary_text: str) -> dict[str, Any] | None:
    kind = payload.get("type")
    try:
        if kind == "memory":
            return MemoryProposal(
                text=summary_text[:2000] or "Save this?",
                kind=payload["kind"],
                subject=payload["subject"],
                predicate=payload["predicate"],
                object=payload["object"],
            ).model_dump(mode="json")
        if kind != "task" or payload.get("confidence") != "high":
            return None
        title = str(payload.get("title", "")).strip()
        due_kind = payload.get("due_kind")
        value = str(payload.get("due_value") or "").strip()
        tz = str(payload.get("timezone") or "")
        due: dict[str, Any]
        if due_kind == "none":
            due = {"kind": "none"}
        elif due_kind == "date":
            zone(tz)
            due = {"kind": "date", "on": date.fromisoformat(value).isoformat(), "timezone": tz}
        elif due_kind == "datetime":
            zone(tz)
            at = datetime.fromisoformat(value)
            if at.tzinfo is None:
                return None  # ambiguous wall-clock time: never guess
            due = {"kind": "datetime", "at": at.isoformat(), "timezone": tz}
        else:
            return None
        return TaskProposal(
            text=summary_text[:2000] or f"Create task “{title}”?",
            title=title,
            due=due,
            priority=int(payload.get("priority", 2)),
            reminder_policy=(
                None
                if payload.get("reminder_policy") in (None, "", "default")
                else payload["reminder_policy"]
            ),
            due_source_text=(
                str(payload["due_source_text"])[:500] if payload.get("due_source_text") else None
            ),
        ).model_dump(mode="json")
    except (KeyError, ValueError, TypeError, ValidationError, ValidationFailed):
        return None
