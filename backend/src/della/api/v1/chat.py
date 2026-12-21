from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy.orm import Session

from della.api.deps import Auth, Ctx, IdemKey, actor_of, envelope, mutate
from della.api.schemas import MessageIn
from della.db import transaction
from della.domain import messages as svc
from della.llm import tools

router = APIRouter(prefix="/v1/chat", tags=["chat"])


@router.post("/messages")
def post_message(body: MessageIn, p: Auth, ctx: Ctx, idempotency_key: IdemKey = None) -> Any:
    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        m = svc.append_user_message(
            s,
            owner_id=p.owner_id,
            device_id=p.device_id,
            scope=p.scope,
            now=ctx.clock.now(),
            body=body.body,
            domain=body.security_domain,
            client_message_id=body.client_message_id,
        )
        out = svc.serialize(m, p.scope)
        out["receipt"] = "persisted"
        out["reply_state"] = "queued"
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
        return envelope([svc.serialize(m, p.scope) for m in rows], next_cursor=cursor)


@router.post("/proposals/{message_id}/confirm")
def confirm(message_id: uuid.UUID, p: Auth, ctx: Ctx, idempotency_key: IdemKey = None) -> Any:
    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        r = tools.confirm_proposal(
            s,
            actor=actor_of(p),
            scope=p.scope,
            now=ctx.clock.now(),
            message_id=message_id,
            date_only_time=ctx.settings.date_only_reminder_time,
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
