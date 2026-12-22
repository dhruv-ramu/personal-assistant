"""Trusted tool registry. The only path from a model proposal to a database write.

A proposal stored on an assistant message is re-validated against its contract and executed
only after the owner confirms it through an authenticated API call."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from della.audit import log as audit
from della.core.errors import Conflict, NotFound, ValidationFailed
from della.domain import recurrence as rec_mod
from della.domain import tasks as task_svc
from della.domain.dates import NO_DUE, Due, make_date_due, make_datetime_due
from della.domain.domains import DomainScope
from della.llm.contracts import (
    MODEL_OUTPUT,
    DueSpec,
    MemoryProposal,
    TaskProposal,
    TaskUpdateProposal,
)
from della.models import Memory, Message
from della.reminders.service import ReminderConfig, reminder_summary


@dataclass(frozen=True)
class ToolResult:
    status: str
    tool: str
    side_effect_ids: list[str]
    data: dict[str, Any]


def due_from_spec(spec: DueSpec) -> Due:
    if spec.kind == "datetime":
        assert spec.at is not None and spec.timezone is not None
        return make_datetime_due(spec.at, spec.timezone)
    if spec.kind == "date":
        assert spec.on is not None
        return make_date_due(spec.on, spec.timezone)
    return NO_DUE


def confirm_proposal(
    session: Session,
    *,
    actor: task_svc.Actor,
    scope: DomainScope,
    now: datetime,
    message_id: uuid.UUID,
    reminders: ReminderConfig,
) -> ToolResult:
    msg = session.get(Message, message_id, with_for_update=True)
    if (
        msg is None
        or msg.owner_id != actor.owner_id
        or msg.domain_id not in scope.ids
        or msg.role != "assistant"
        or msg.proposal_json is None
    ):
        raise NotFound("Proposal not found.")
    if msg.proposal_state != "proposed":
        raise Conflict(f"Proposal is already {msg.proposal_state}.", code="proposal_closed")
    try:
        proposal = MODEL_OUTPUT.validate_python(msg.proposal_json)
    except ValidationError as exc:
        raise ValidationFailed(
            "Stored proposal failed validation.", code="proposal_invalid"
        ) from exc
    domain = scope.slug_for(msg.domain_id)
    assert domain is not None
    if isinstance(proposal, TaskProposal):
        task = task_svc.create_task(
            session,
            actor=actor,
            scope=scope,
            now=now,
            title=proposal.title,
            detail=None,
            priority=proposal.priority,
            due=due_from_spec(proposal.due),
            domain=domain,
            source_kind="chat_proposal",
            source_ref=str(msg.id),
            reminders=reminders,
            reminder_policy=proposal.reminder_policy,
            due_source_text=proposal.due_source_text,
        )
        result = ToolResult(
            "ok",
            "create_internal_task",
            [str(task.id)],
            {
                "task": {
                    **task_svc.serialize(task, scope, now, actor.home_timezone),
                    "reminder_summary": reminder_summary(session, task, now),
                    "reminders": task_svc.reminders(session, task.id),
                }
            },
        )
    elif isinstance(proposal, TaskUpdateProposal):
        result = _apply_task_update(session, actor, scope, now, proposal, reminders)
    elif isinstance(proposal, MemoryProposal):
        mem = Memory(
            owner_id=actor.owner_id,
            domain_id=msg.domain_id,
            kind=proposal.kind,
            subject_text=proposal.subject,
            predicate=proposal.predicate,
            object_text=proposal.object,
            source_message_id=msg.reply_to_id,
            recorded_at=now,
            valid_from=now,
            last_confirmed_at=now,
            source_confidence="user_confirmed",
        )
        session.add(mem)
        session.flush()
        result = ToolResult("ok", "save_memory", [str(mem.id)], {"memory_id": str(mem.id)})
    else:
        raise ValidationFailed("This message has nothing to confirm.", code="not_a_proposal")
    msg.proposal_state = "confirmed"
    audit.record(
        session,
        now=now,
        action=f"tool.{result.tool}",
        result_code="ok",
        owner_id=actor.owner_id,
        actor_kind=actor.kind,
        actor_id=actor.id,
        object_kind="message",
        object_id=msg.id,
        metadata={"side_effect_ids": result.side_effect_ids},
    )
    return result


def dismiss_proposal(
    session: Session,
    *,
    actor: task_svc.Actor,
    scope: DomainScope,
    now: datetime,
    message_id: uuid.UUID,
) -> None:
    msg = session.get(Message, message_id, with_for_update=True)
    if (
        msg is None
        or msg.owner_id != actor.owner_id
        or msg.domain_id not in scope.ids
        or msg.proposal_json is None
    ):
        raise NotFound("Proposal not found.")
    if msg.proposal_state != "proposed":
        raise Conflict(f"Proposal is already {msg.proposal_state}.", code="proposal_closed")
    msg.proposal_state = "dismissed"


def _apply_task_update(
    session: Session,
    actor: task_svc.Actor,
    scope: DomainScope,
    now: datetime,
    p: TaskUpdateProposal,
    reminders: ReminderConfig,
) -> ToolResult:
    """Apply a confirmed task change at the version the owner saw (else 409, never overwrite)."""
    task_id = uuid.UUID(p.task_id)
    c = p.changes
    if c.mark_done:
        task = task_svc.complete_task(
            session,
            actor=actor,
            scope=scope,
            now=now,
            task_id=task_id,
            expected_version=p.task_version,
            note=None,
            reminders=reminders,
        )
    else:
        changes: dict[str, Any] = {}
        if c.title:
            changes["title"] = c.title
        if c.priority is not None:
            changes["priority"] = c.priority
        if c.due is not None:
            changes["due"] = due_from_spec(c.due)
        if c.repeat is not None:
            if c.repeat == "none":
                changes["recurrence"] = None
            else:
                current = task_svc.get_task(session, actor.owner_id, scope, task_id)
                due = changes.get("due") or task_svc.due_of(current)
                first = task_svc.occurrence_date(due)
                if first is None:
                    raise ValidationFailed(
                        "A repeating task needs a due date.", code="invalid_recurrence"
                    )
                changes["recurrence"] = rec_mod.validate(
                    c.repeat, c.repeat_interval, [], "last_day", None, None, first
                )
        task = task_svc.update_task(
            session,
            actor=actor,
            scope=scope,
            now=now,
            task_id=task_id,
            expected_version=p.task_version,
            changes=changes,
            reminders=reminders,
        )
    return ToolResult(
        "ok",
        "update_internal_task",
        [str(task.id)],
        {
            "task": {
                **task_svc.serialize(task, scope, now, actor.home_timezone),
                "reminder_summary": reminder_summary(session, task, now),
                "reminders": task_svc.reminders(session, task.id),
            }
        },
    )
