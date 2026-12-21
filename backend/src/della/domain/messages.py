"""Append-only chat log. A user message is committed (with its ingestion event and the job
that will produce the reply) before the client receives a receipt."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from della.domain.domains import DomainScope
from della.models import Message

CHAT_REPLY_JOB = "chat.respond"
MAX_BODY = 20000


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
