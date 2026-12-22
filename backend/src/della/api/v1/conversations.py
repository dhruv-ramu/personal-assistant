"""Conversations, turns, runs and the replayable SSE event stream."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from della.api.deps import Auth, Ctx, IdemKey, IfMatch, actor_of, envelope, mutate
from della.api.schemas import ConversationCreateIn, ConversationPatchIn, TurnIn
from della.auth.deps import authenticate, parse_bearer
from della.core.errors import AppError, ValidationFailed
from della.db import transaction
from della.domain import chat as svc
from della.domain import tasks as task_svc
from della.llm import tools
from della.models import Task
from della.reminders.service import ReminderConfig

router = APIRouter(prefix="/v1/chat", tags=["chat"])

TERMINAL_EVENTS = {"run_completed", "run_failed", "run_cancelled"}
HEARTBEAT_SECONDS = 15.0
POLL_SECONDS = 0.3
MAX_STREAM_SECONDS = 600.0
REAUTH_SECONDS = 30.0


@router.get("/conversations")
def list_conversations(
    p: Auth,
    ctx: Ctx,
    limit: int = Query(30, ge=1, le=100),
    cursor: str | None = None,
    include_archived: bool = False,
) -> Any:
    with transaction(ctx.factory) as s:
        rows, nxt = svc.list_conversations(
            s,
            owner_id=p.owner_id,
            scope=p.scope,
            include_archived=include_archived,
            limit=limit,
            cursor=cursor,
        )
        return envelope([svc.serialize_conversation(c, p.scope) for c in rows], next_cursor=nxt)


@router.post("/conversations")
def create_conversation(
    body: ConversationCreateIn, p: Auth, ctx: Ctx, idempotency_key: IdemKey = None
) -> Any:
    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        c = svc.create_conversation(
            s,
            owner_id=p.owner_id,
            scope=p.scope,
            domain=body.security_domain,
            title=body.title,
            now=ctx.clock.now(),
        )
        return 201, svc.serialize_conversation(c, p.scope)

    return mutate(
        ctx,
        p,
        scope="POST /v1/chat/conversations",
        key=idempotency_key,
        required=False,
        payload=body.model_dump(mode="json"),
        fn=fn,
    )


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        c = svc.get_conversation(s, p.owner_id, p.scope, conversation_id)
        return envelope(svc.serialize_conversation(c, p.scope))


@router.patch("/conversations/{conversation_id}")
def patch_conversation(
    conversation_id: uuid.UUID,
    body: ConversationPatchIn,
    p: Auth,
    ctx: Ctx,
    if_match: IfMatch = None,
) -> Any:
    version = (
        int(if_match.strip().strip('"')) if if_match and if_match.strip('" ').isdigit() else None
    )
    with transaction(ctx.factory) as s:
        c = svc.patch_conversation(
            s,
            owner_id=p.owner_id,
            scope=p.scope,
            conversation_id=conversation_id,
            expected_version=version,
            title=body.title,
            archived=body.archived,
            now=ctx.clock.now(),
        )
        return envelope(svc.serialize_conversation(c, p.scope))


@router.get("/thread")
def thread(p: Auth, ctx: Ctx) -> Any:
    """The owner's one continuous conversation with Della (created/adopted on first use)."""
    with transaction(ctx.factory) as s:
        c = svc.primary_conversation(s, owner_id=p.owner_id, scope=p.scope, now=ctx.clock.now())
        return envelope(svc.serialize_conversation(c, p.scope))


@router.get("/thread/messages")
def thread_messages(
    p: Auth,
    ctx: Ctx,
    before_seq: int | None = Query(None, ge=1),
    after_seq: int | None = Query(None, ge=0),
    limit: int = Query(50, ge=1, le=200),
) -> Any:
    with transaction(ctx.factory) as s:
        rows, cursor = svc.thread_messages(
            s,
            owner_id=p.owner_id,
            scope=p.scope,
            before_seq=before_seq,
            after_seq=after_seq,
            limit=limit,
        )
        atts = svc.attachments_by_message(s, [m.id for m in rows], p.scope)
        return envelope(
            [svc.serialize_message(m, p.scope, atts.get(m.id)) for m in rows], next_cursor=cursor
        )


@router.get("/thread/search")
def thread_search(
    p: Auth,
    ctx: Ctx,
    q: str = Query(min_length=1, max_length=200),
    limit: int = Query(30, ge=1, le=100),
) -> Any:
    with transaction(ctx.factory) as s:
        rows = svc.search_thread(s, owner_id=p.owner_id, scope=p.scope, q=q, limit=limit)
        return envelope([svc.serialize_message(m, p.scope) for m in rows])


@router.get("/thread/pinned")
def thread_pinned(p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        rows = svc.pinned_messages(s, owner_id=p.owner_id, scope=p.scope)
        return envelope([svc.serialize_message(m, p.scope) for m in rows])


class PinIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pinned: bool


class ReactionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reaction: str | None = Field(default=None, max_length=16)


@router.post("/messages/{message_id}/pin")
def pin_message(
    message_id: uuid.UUID, body: PinIn, p: Auth, ctx: Ctx, idempotency_key: IdemKey = None
) -> Any:
    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        m = svc.set_pin(
            s,
            owner_id=p.owner_id,
            scope=p.scope,
            message_id=message_id,
            pinned=body.pinned,
            now=ctx.clock.now(),
        )
        return 200, svc.serialize_message(m, p.scope)

    return mutate(
        ctx,
        p,
        scope=f"pin:{message_id}",
        key=idempotency_key,
        required=False,
        payload=body.model_dump(),
        fn=fn,
    )


@router.post("/messages/{message_id}/reaction")
def react(
    message_id: uuid.UUID, body: ReactionIn, p: Auth, ctx: Ctx, idempotency_key: IdemKey = None
) -> Any:
    """Tapback on a message. Two act, both as explicit owner actions:
    👍 on an open proposal confirms it (same tool path as the Confirm button);
    ✅ on a message linked to a task (e.g. an overdue nudge) completes that task."""

    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        now = ctx.clock.now()
        m = svc.set_reaction(
            s, owner_id=p.owner_id, scope=p.scope, message_id=message_id, reaction=body.reaction
        )
        effect: dict[str, Any] | None = None
        if body.reaction == "thumbs_up" and m.proposal_json and m.proposal_state == "proposed":
            r = tools.confirm_proposal(
                s,
                actor=actor_of(p),
                scope=p.scope,
                now=now,
                message_id=m.id,
                reminders=ReminderConfig.from_settings(ctx.settings),
            )
            effect = {"kind": "proposal_confirmed", "tool": r.tool, **r.data}
        elif body.reaction == "check" and m.ref_task_id is not None:
            task = s.get(Task, m.ref_task_id)
            if task is not None and task.state not in ("completed", "cancelled"):
                done = task_svc.complete_task(
                    s,
                    actor=actor_of(p),
                    scope=p.scope,
                    now=now,
                    task_id=task.id,
                    expected_version=task.version,
                    note=None,
                    reminders=ReminderConfig.from_settings(ctx.settings),
                )
                effect = {
                    "kind": "task_completed",
                    "task": task_svc.serialize(done, p.scope, now, p.home_timezone),
                }
        s.flush()  # keep the confirmed/completed state (a refresh here would discard it)
        return 200, {"message": svc.serialize_message(m, p.scope), "effect": effect}

    return mutate(
        ctx,
        p,
        scope=f"react:{message_id}",
        key=idempotency_key,
        required=False,
        payload=body.model_dump(),
        fn=fn,
    )


@router.get("/conversations/{conversation_id}/messages")
def conversation_messages(
    conversation_id: uuid.UUID,
    p: Auth,
    ctx: Ctx,
    before_seq: int | None = Query(None, ge=1),
    after_seq: int | None = Query(None, ge=0),
    limit: int = Query(50, ge=1, le=200),
) -> Any:
    with transaction(ctx.factory) as s:
        rows, cursor = svc.conversation_messages(
            s,
            owner_id=p.owner_id,
            scope=p.scope,
            conversation_id=conversation_id,
            before_seq=before_seq,
            after_seq=after_seq,
            limit=limit,
        )
        atts = svc.attachments_by_message(s, [m.id for m in rows], p.scope)
        return envelope(
            [svc.serialize_message(m, p.scope, atts.get(m.id)) for m in rows], next_cursor=cursor
        )


def _submit(ctx: Any, p: Any, body: TurnIn, key: str | None) -> Any:
    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        return 202, svc.submit_turn(
            s,
            ctx.settings,
            owner_id=p.owner_id,
            device_id=p.device_id,
            scope=p.scope,
            now=ctx.clock.now(),
            conversation_id=body.conversation_id,
            client_event_id=body.client_event_id,
            text=body.text,
            attachment_ids=body.attachment_ids,
            lane=body.requested_model_lane,
            domain=body.security_domain,
        )

    try:
        return mutate(
            ctx,
            p,
            scope="POST /v1/chat/turns",
            key=key,
            required=True,
            payload=body.model_dump(mode="json"),
            fn=fn,
        )
    except IntegrityError as exc:
        # A concurrent request with a different key but the same client_event_id won the race.
        if "client_message_id" not in str(exc.orig):
            raise
        with transaction(ctx.factory) as s:
            existing = svc._existing_turn(s, p.owner_id, body.client_event_id)
        if existing is None:
            raise
        return envelope(existing, 202, headers={"Idempotent-Replayed": "true"})


@router.post("/turns")
def submit_turn(body: TurnIn, p: Auth, ctx: Ctx, idempotency_key: IdemKey = None) -> Any:
    return _submit(ctx, p, body, idempotency_key)


@router.get("/runs/{run_id}")
def run_status(run_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        run = svc.get_run(s, p.owner_id, p.scope, run_id)
        return envelope(svc.run_status(s, run, p.scope))


@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        run = svc.get_run(s, p.owner_id, p.scope, run_id, for_update=True)
        svc.request_cancel(s, run, ctx.clock.now())
        return envelope({"run_id": str(run.id), "state": run.state})


def _sse(seq: int | None, event: str, data: dict[str, Any]) -> str:
    head = f"id: {seq}\n" if seq is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


@router.get("/runs/{run_id}/events")
async def run_events(
    run_id: uuid.UUID,
    request: Request,
    p: Auth,
    ctx: Ctx,
    after: int | None = Query(None, ge=0),
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> Any:
    if after is None and last_event_id is not None:
        if not last_event_id.isdigit():
            raise ValidationFailed("Invalid Last-Event-ID.", code="invalid_cursor")
        after = int(last_event_id)
    cursor = after or 0
    token = parse_bearer(authorization)

    def authorize() -> None:
        with transaction(ctx.factory) as s:
            svc.get_run(s, p.owner_id, p.scope, run_id)

    await run_in_threadpool(authorize)

    def fetch(after_seq: int) -> list[tuple[int, str, dict[str, Any]]]:
        with transaction(ctx.factory) as s:
            return [(e.seq, e.type, e.payload_json) for e in svc.events_after(s, run_id, after_seq)]

    def still_authorized() -> bool:
        try:
            with transaction(ctx.factory) as s:
                authenticate(s, token, ctx.clock.now())
            return True
        except AppError:
            return False

    async def gen() -> Any:
        nonlocal cursor
        started = last_beat = last_auth = time.monotonic()
        yield ": connected\n\n"
        while True:
            if await request.is_disconnected():
                return
            now_m = time.monotonic()
            if now_m - last_auth > REAUTH_SECONDS:
                if not await run_in_threadpool(still_authorized):
                    yield _sse(None, "stream_closed", {"reason": "unauthorized"})
                    return
                last_auth = now_m
            events = await run_in_threadpool(fetch, cursor)
            for seq, type_, payload in events:
                cursor = seq
                yield _sse(seq, type_, {**payload, "seq": seq})
                if type_ in TERMINAL_EVENTS:
                    return
            if now_m - started > MAX_STREAM_SECONDS:
                yield _sse(None, "stream_timeout", {"resume_after": cursor})
                return
            if now_m - last_beat > HEARTBEAT_SECONDS:
                yield ": heartbeat\n\n"
                last_beat = now_m
            await asyncio.sleep(POLL_SECONDS)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
