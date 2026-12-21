"""Job handlers. Each runs *outside* the lease transaction and opens its own short transaction.

Gate A has no live push provider: `reminder.fire` records acceptance by an internal MOCK SINK.
That is not a notification on any device and is never reported as one."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from della.config import Settings
from della.db import transaction
from della.domain.reminders import OPEN_STATES
from della.llm.contracts import MODEL_OUTPUT, PROPOSAL_TYPES
from della.llm.provider import ModelRequest, get_provider
from della.models import IngestionEvent, Message, NotificationAttempt, ReminderInstance, Task, User

log = logging.getLogger("della.jobs")


class RetryableError(Exception):
    pass


class TerminalError(Exception):
    pass


@dataclass
class JobContext:
    factory: sessionmaker[Session]
    settings: Settings
    now: Callable[[], datetime]


Handler = Callable[[JobContext, dict[str, Any]], None]


def reminder_fire(ctx: JobContext, payload: dict[str, Any]) -> None:
    try:
        rid = uuid.UUID(str(payload["reminder_instance_id"]))
    except (KeyError, ValueError) as exc:
        raise TerminalError("malformed reminder payload") from exc
    with transaction(ctx.factory) as s:
        inst = s.get(ReminderInstance, rid, with_for_update=True)
        if inst is None:
            raise TerminalError("reminder instance missing")
        task = s.get(Task, inst.task_id)
        now = ctx.now()
        if (
            inst.state != "scheduled"
            or task is None
            or task.state not in OPEN_STATES
            or task.version != inst.task_version
        ):
            if inst.state == "scheduled":
                inst.state, inst.cancelled_at = "obsolete", now
            log.info("reminder obsolete; not sent", extra={"reminder_id": str(rid)})
            return
        s.add(
            NotificationAttempt(
                reminder_instance_id=inst.id,
                channel="mock_sink",
                attempted_at=now,
                state="accepted_by_mock_sink",
            )
        )
        inst.state = "fired"
        log.info(
            "MOCK DELIVERY: reminder accepted by internal mock sink (no device notified)",
            extra={"reminder_id": str(rid), "task_id": str(task.id)},
        )


def chat_respond(ctx: JobContext, payload: dict[str, Any]) -> None:
    try:
        mid = uuid.UUID(str(payload["message_id"]))
    except (KeyError, ValueError) as exc:
        raise TerminalError("malformed chat payload") from exc
    with transaction(ctx.factory) as s:
        msg = s.get(Message, mid)
        if msg is None:
            raise TerminalError("message missing")
        owner = s.get(User, msg.owner_id)
        assert owner is not None
        request = ModelRequest(text=msg.body, now=ctx.now(), timezone=owner.current_timezone)
        domain_id, owner_id, ingestion_id = msg.domain_id, msg.owner_id, msg.ingestion_event_id
    # The provider call happens outside any DB transaction.
    provider = get_provider(ctx.settings.ai_provider)
    raw = provider.respond(request)
    try:
        output = MODEL_OUTPUT.validate_python(raw)
    except ValidationError as exc:
        raise RetryableError("model returned output that failed schema validation") from exc
    with transaction(ctx.factory) as s:
        already = s.scalar(
            select(Message.id).where(Message.reply_to_id == mid, Message.role == "assistant")
        )
        if already is not None:
            return  # a previous attempt committed the reply before crashing; don't duplicate
        is_proposal = isinstance(output, PROPOSAL_TYPES)
        s.add(
            Message(
                owner_id=owner_id,
                domain_id=domain_id,
                role="assistant",
                body=output.text,
                reply_to_id=mid,
                model_provider=provider.name,
                is_mock=provider.is_mock,
                proposal_json=output.model_dump(mode="json") if is_proposal else None,
                proposal_state="proposed" if is_proposal else None,
                created_at=ctx.now(),
            )
        )
        if ingestion_id is not None:
            ev = s.get(IngestionEvent, ingestion_id)
            if ev is not None:
                ev.processing_state = "complete"


HANDLERS: dict[str, Handler] = {"reminder.fire": reminder_fire, "chat.respond": chat_respond}
