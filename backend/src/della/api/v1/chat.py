"""Gate A chat endpoints, kept for compatibility. New clients use /v1/chat/turns and
/v1/chat/conversations. A legacy message becomes a turn in the most recent conversation."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from della.api.deps import Auth, Ctx, IdemKey, actor_of, envelope, mutate
from della.api.schemas import MessageIn
from della.db import transaction
from della.domain import chat as chat_svc
from della.domain import messages as svc
from della.llm import tools
from della.models import Conversation, Message
from della.reminders.service import ReminderConfig

router = APIRouter(prefix="/v1/chat", tags=["chat"])


@router.post("/messages")
def post_message(body: MessageIn, p: Auth, ctx: Ctx, idempotency_key: IdemKey = None) -> Any:
    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        domain_id = p.scope.require(body.security_domain)
        conv = s.scalar(
            select(Conversation)
            .where(
                Conversation.owner_id == p.owner_id,
                Conversation.domain_id == domain_id,
                Conversation.archived_at.is_(None),
            )
            .order_by(Conversation.updated_at.desc())
            .limit(1)
        )
        receipt = chat_svc.submit_turn(
            s,
            ctx.settings,
            owner_id=p.owner_id,
            device_id=p.device_id,
            scope=p.scope,
            now=ctx.clock.now(),
            conversation_id=conv.id if conv else None,
            client_event_id=body.client_message_id,
            text=body.body,
            attachment_ids=[],
            lane="balanced",
            domain=body.security_domain,
        )
        msg = s.get(Message, uuid.UUID(receipt["user_message_id"]))
        assert msg is not None
        out = chat_svc.serialize_message(msg, p.scope)
        out.update(
            receipt=receipt["run_state"] and "persisted",
            reply_state="queued",
            run_id=receipt["run_id"],
            stream_path=receipt["stream_path"],
        )
        return 201, out

    key = idempotency_key or f"client-message:{body.client_message_id}"
    return mutate(
        ctx,
        p,
        scope="POST /v1/chat/messages",
        key=key,
        required=True,
        payload=body.model_dump(mode="json"),
        fn=fn,
    )


@router.get("/messages")
def get_messages(
    p: Auth,
    ctx: Ctx,
    after_seq: int | None = Query(None, ge=0),
    before_seq: int | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=200),
) -> Any:
    with transaction(ctx.factory) as s:
        rows, cursor = svc.list_messages(
            s,
            owner_id=p.owner_id,
            scope=p.scope,
            after_seq=after_seq,
            before_seq=before_seq,
            limit=limit,
        )
        return envelope([chat_svc.serialize_message(m, p.scope) for m in rows], next_cursor=cursor)


@router.post("/proposals/{message_id}/confirm")
def confirm(message_id: uuid.UUID, p: Auth, ctx: Ctx, idempotency_key: IdemKey = None) -> Any:
    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        r = tools.confirm_proposal(
            s,
            actor=actor_of(p),
            scope=p.scope,
            now=ctx.clock.now(),
            message_id=message_id,
            reminders=ReminderConfig.from_settings(ctx.settings),
        )
        return 200, {
            "status": r.status,
            "tool": r.tool,
            "side_effect_ids": r.side_effect_ids,
            **r.data,
        }

    return mutate(
        ctx,
        p,
        scope=f"confirm:{message_id}",
        key=idempotency_key,
        required=False,
        payload={"m": str(message_id)},
        fn=fn,
    )


@router.post("/proposals/{message_id}/dismiss")
def dismiss(message_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        tools.dismiss_proposal(
            s, actor=actor_of(p), scope=p.scope, now=ctx.clock.now(), message_id=message_id
        )
    return envelope({"status": "dismissed"})
