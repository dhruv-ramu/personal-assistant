"""Append-only chat log. A user message is committed (with its ingestion event and the job
that will produce the reply) before the client receives a receipt."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from della.audit import log as audit
from della.core.errors import ValidationFailed
from della.core.trace import get_trace_id
from della.domain.domains import DomainScope
from della.jobs import queue
from della.models import IngestionEvent, Message

CHAT_REPLY_JOB = "chat.respond"
MAX_BODY = 20000


def serialize(m: Message, scope: DomainScope) -> dict[str, Any]:
    return {
        "id": str(m.id),
        "seq": m.seq,
        "role": m.role,
        "body": m.body,
        "domain": scope.slug_for(m.domain_id),
        "client_message_id": str(m.client_message_id) if m.client_message_id else None,
        "reply_to_id": str(m.reply_to_id) if m.reply_to_id else None,
        "is_mock": m.is_mock,
        "model_provider": m.model_provider,
        "proposal": m.proposal_json,
        "proposal_state": m.proposal_state,
        "created_at": m.created_at.isoformat(),
    }


def append_user_message(
    session: Session,
    *,
    owner_id: uuid.UUID,
    device_id: uuid.UUID,
    scope: DomainScope,
    now: datetime,
    body: str,
    domain: str,
    client_message_id: uuid.UUID,
) -> Message:
    if not body.strip():
        raise ValidationFailed("Message must not be empty.", code="body_required")
    if len(body) > MAX_BODY:
        raise ValidationFailed("Message is too long.", code="body_too_long")
    domain_id = scope.require(domain)
    event = IngestionEvent(
        owner_id=owner_id,
        domain_id=domain_id,
        channel="chat",
        external_key=f"{device_id}:{client_message_id}",
        content_hash=hashlib.sha256(body.encode()).hexdigest(),
        occurred_at=now,
        received_at=now,
        processing_state="queued",
        trace_id=get_trace_id(),
    )
    session.add(event)
    session.flush()
    msg = Message(
        owner_id=owner_id,
        domain_id=domain_id,
        role="user",
        body=body,
        device_id=device_id,
        client_message_id=client_message_id,
        ingestion_event_id=event.id,
        created_at=now,
    )
    session.add(msg)
    session.flush()
    queue.enqueue(
        session,
        kind=CHAT_REPLY_JOB,
        payload={"message_id": str(msg.id)},
        run_at=now,
        idempotency_key=f"chat-reply:{msg.id}",
        now=now,
        max_attempts=3,
        priority=3,
    )
    audit.record(
        session,
        now=now,
        action="chat.message.create",
        result_code="ok",
        owner_id=owner_id,
        actor_kind="device",
        actor_id=str(device_id),
        object_kind="message",
        object_id=msg.id,
        metadata={"domain": domain},
    )
    return msg


def list_messages(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    after_seq: int | None,
    before_seq: int | None,
    limit: int,
) -> tuple[list[Message], int | None]:
    stmt = select(Message).where(Message.owner_id == owner_id, Message.domain_id.in_(scope.ids))
    if after_seq is not None:
        rows = list(
            session.scalars(stmt.where(Message.seq > after_seq).order_by(Message.seq).limit(limit))
        )
        return rows, (rows[-1].seq if rows else after_seq)
    if before_seq is not None:
        stmt = stmt.where(Message.seq < before_seq)
    rows = list(session.scalars(stmt.order_by(Message.seq.desc()).limit(limit)))
    rows.reverse()
    return rows, (rows[-1].seq if rows else None)
