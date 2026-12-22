"""Validate untrusted model proposals into the Gate A proposal contracts. Invalid, ambiguous or
low-confidence proposals are dropped (the reply text still stands); nothing is ever executed."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import ValidationError

from della.core.errors import ValidationFailed
from della.domain.dates import zone
from della.llm.contracts import MemoryProposal, TaskChanges, TaskProposal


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
        if kind == "task_update":
            return _task_update(payload, summary_text)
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


def _due(due_kind: Any, value: str, tz: str) -> dict[str, Any] | None:
    if due_kind == "none":
        return {"kind": "none"}
    if due_kind == "date":
        zone(tz)
        return {"kind": "date", "on": date.fromisoformat(value).isoformat(), "timezone": tz}
    if due_kind == "datetime":
        zone(tz)
        at = datetime.fromisoformat(value)
        if at.tzinfo is None:
            raise ValueError("ambiguous wall-clock time")
        return {"kind": "datetime", "at": at.isoformat(), "timezone": tz}
    raise ValueError("bad due kind")


def _task_update(payload: dict[str, Any], summary_text: str) -> dict[str, Any] | None:
    """Shape-check only. The task itself (owner, domain, open, version, current values) is
    checked against the database when the reply is finalized (`generation._complete`)."""
    if payload.get("confidence") != "high":
        return None
    changes: dict[str, Any] = {}
    if str(payload.get("new_title") or "").strip():
        changes["title"] = str(payload["new_title"]).strip()
    dk = payload.get("due_kind")
    if dk not in (None, "", "unchanged"):
        changes["due"] = _due(
            dk, str(payload.get("due_value") or "").strip(), str(payload.get("timezone") or "")
        )
    prio = payload.get("priority", -1)
    if isinstance(prio, int) and prio >= 0:
        changes["priority"] = prio
    rep = payload.get("repeat")
    if rep not in (None, "", "unchanged"):
        changes["repeat"] = rep
        changes["repeat_interval"] = int(payload.get("repeat_interval") or 1)
    if payload.get("mark_done") is True:
        changes["mark_done"] = True
    checked = TaskChanges(**changes).model_dump(mode="json", exclude_defaults=True)
    task_id = str(payload.get("task_id", "")).strip()
    uuid.UUID(task_id)
    return {
        "type": "task_update_proposal",
        "text": summary_text[:2000] or "Update this task?",
        "task_id": task_id,
        "changes": checked,
        # task_version, task_title and before are filled from the database at finalize time.
    }


def _due_label(t: Any) -> str:
    from della.domain.dates import zone as _zone

    if t.due_kind == "datetime" and t.due_at is not None:
        local = t.due_at.astimezone(_zone(t.due_timezone or "UTC"))
        return str(local.strftime("%a %b %d, %I:%M %p")).replace(" 0", " ")
    if t.due_kind == "date" and t.due_date is not None:
        return str(t.due_date.strftime("%a %b %d")).replace(" 0", " ")
    return "No date"


def enrich_task_update(
    session: Any, proposal: dict[str, Any], owner_id: uuid.UUID, domain_id: uuid.UUID
) -> dict[str, Any] | None:
    """Bind a model's task-update proposal to a real, open task in this conversation's domain
    (else drop it), pinning the version and the current values the owner will see."""
    from della.llm.contracts import MODEL_OUTPUT
    from della.models import Task
    from della.reminders.service import OPEN_STATES

    try:
        task = session.get(Task, uuid.UUID(proposal["task_id"]))
    except (KeyError, ValueError):
        return None
    if (
        task is None
        or task.owner_id != owner_id
        or task.domain_id != domain_id
        or task.deleted_at is not None
        or task.state not in OPEN_STATES
    ):
        return None
    rec = (task.recurrence or {}).get("freq")
    full = {
        **proposal,
        "task_version": task.version,
        "task_title": task.title,
        "before": {
            "due": _due_label(task),
            "priority": str(task.priority),
            "repeat": rec or "none",
        },
    }
    try:
        return MODEL_OUTPUT.validate_python(full).model_dump(mode="json")
    except ValidationError:
        return None
