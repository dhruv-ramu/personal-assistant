"""Memories: list, create, correct (supersede), confirm, delete, hybrid search."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import Field
from sqlalchemy.orm import Session

from della.api.deps import Auth, Ctx, IdemKey, envelope, mutate
from della.api.schemas import _In
from della.db import transaction
from della.domain import memory as svc

router = APIRouter(prefix="/v1/memories", tags=["memories"])
Kind = Literal["semantic", "episodic", "procedural", "prospective", "spatial", "decision"]


class MemoryIn(_In):
    kind: Kind = "semantic"
    subject: str = Field(min_length=1, max_length=300)
    predicate: str = Field(default="note", min_length=1, max_length=80)
    object: str = Field(min_length=1, max_length=1000)
    note: str | None = Field(default=None, max_length=2000)
    security_domain: str = "personal"


class CorrectIn(_In):
    subject: str | None = Field(default=None, min_length=1, max_length=300)
    object: str | None = Field(default=None, min_length=1, max_length=1000)
    note: str | None = Field(default=None, max_length=2000)


def _out(s: Session, m: Any, p: Any) -> dict[str, Any]:
    return svc.serialize(m, p.scope, svc.conversation_for_message(s, m.source_message_id))


@router.get("")
def list_(
    p: Auth,
    ctx: Ctx,
    kind: Kind | None = None,
    include_history: bool = False,
    limit: int = Query(100, ge=1, le=500),
) -> Any:
    with transaction(ctx.factory) as s:
        rows = svc.list_memories(
            s, p.owner_id, p.scope, kind=kind, include_history=include_history, limit=limit
        )
        return envelope([_out(s, m, p) for m in rows])


@router.get("/search")
def search(
    p: Auth,
    ctx: Ctx,
    q: str = Query(min_length=1, max_length=300),
    types: str = "memory,document",
    limit: int = Query(20, ge=1, le=50),
) -> Any:
    kinds = tuple(t for t in types.split(",") if t in ("memory", "document"))
    with transaction(ctx.factory) as s:
        return envelope(
            svc.search(
                s,
                owner_id=p.owner_id,
                scope=p.scope,
                query=q,
                now=ctx.clock.now(),
                kinds=kinds or ("memory",),
                limit=limit,
            )
        )


@router.get("/{memory_id}")
def get(memory_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        return envelope(_out(s, svc.get(s, p.owner_id, p.scope, memory_id), p))


@router.post("")
def create(body: MemoryIn, p: Auth, ctx: Ctx, idempotency_key: IdemKey = None) -> Any:
    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        m = svc.create(
            s,
            owner_id=p.owner_id,
            scope=p.scope,
            now=ctx.clock.now(),
            actor_id=str(p.device_id),
            domain=body.security_domain,
            kind=body.kind,
            subject=body.subject,
            predicate=body.predicate,
            obj=body.object,
            note=body.note,
        )
        return 201, _out(s, m, p)

    return mutate(
        ctx,
        p,
        scope="POST /v1/memories",
        key=idempotency_key,
        required=True,
        payload=body.model_dump(mode="json"),
        fn=fn,
    )


@router.post("/{memory_id}/correct")
def correct(
    memory_id: uuid.UUID, body: CorrectIn, p: Auth, ctx: Ctx, idempotency_key: IdemKey = None
) -> Any:
    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        m = svc.correct(
            s,
            owner_id=p.owner_id,
            scope=p.scope,
            now=ctx.clock.now(),
            actor_id=str(p.device_id),
            memory_id=memory_id,
            subject=body.subject,
            obj=body.object,
            note=body.note,
        )
        return 201, _out(s, m, p)

    return mutate(
        ctx,
        p,
        scope=f"correct:{memory_id}",
        key=idempotency_key,
        required=False,
        payload=body.model_dump(mode="json"),
        fn=fn,
    )


@router.post("/{memory_id}/confirm")
def confirm(memory_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        m = svc.confirm(
            s, owner_id=p.owner_id, scope=p.scope, now=ctx.clock.now(), memory_id=memory_id
        )
        return envelope(_out(s, m, p))


@router.delete("/{memory_id}")
def delete(memory_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        svc.delete(
            s,
            owner_id=p.owner_id,
            scope=p.scope,
            now=ctx.clock.now(),
            actor_id=str(p.device_id),
            memory_id=memory_id,
        )
    return envelope({"deleted": True, "id": str(memory_id)})
