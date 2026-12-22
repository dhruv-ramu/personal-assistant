"""Conversations, turn submission, run status and cancellation.

A turn is accepted only if the provider/model is configured, attachments are authorized and ready,
the model supports them, concurrency/rate limits allow it and budget is reserved. Then one
transaction persists: ingestion event, user message, pending assistant message, attachments,
ai_run, first event, ledger reservation and the `ai.generate` job."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from della.audit import log as audit
from della.auth import ratelimit
from della.config import Settings
from della.core.errors import AppError, Conflict, NotFound, ValidationFailed
from della.core.trace import get_trace_id
from della.domain.domains import DomainScope
from della.jobs import queue
from della.llm import budget
from della.llm.context import estimate_input_tokens
from della.llm.providers import Lane, ModelCapabilityError, resolve_model
from della.llm.registry import estimate_usd
from della.media import artifacts as art_svc
from della.models import (
    AIRun,
    AIRunEvent,
    Artifact,
    Conversation,
    IngestionEvent,
    Message,
    MessageAttachment,
)

GENERATE_JOB = "ai.generate"
ACTIVE_STATES = ("queued", "running", "cancel_requested")
TERMINAL_STATES = ("completed", "failed", "interrupted", "cancelled", "budget_rejected")
MAX_TEXT = 20_000


class TooManyActiveRuns(AppError):
    status_code = 429
    code = "too_many_active_runs"
    retryable = True


# ----------------------------------------------------------------------------- conversations


def serialize_conversation(c: Conversation, scope: DomainScope) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "title": c.title,
        "domain": scope.slug_for(c.domain_id),
        "last_message_preview": c.last_message_preview,
        "created_at": c.created_at.isoformat(),
        "updated_at": c.updated_at.isoformat(),
        "archived": c.archived_at is not None,
        "version": c.version,
    }


def get_conversation(
    session: Session,
    owner_id: uuid.UUID,
    scope: DomainScope,
    conversation_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> Conversation:
    q = select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.owner_id == owner_id,
        Conversation.domain_id.in_(scope.ids),
    )
    if for_update:
        q = q.with_for_update()
    c = session.scalar(q)
    if c is None:
        raise NotFound("Conversation not found.")
    return c


def create_conversation(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    domain: str,
    title: str | None,
    now: datetime,
) -> Conversation:
    c = Conversation(
        id=uuid.uuid4(),
        owner_id=owner_id,
        domain_id=scope.require(domain),
        title=(title or "New chat").strip()[:200] or "New chat",
        created_at=now,
        updated_at=now,
        version=1,
    )
    session.add(c)
    session.flush()
    return c


def primary_conversation(
    session: Session, *, owner_id: uuid.UUID, scope: DomainScope, now: datetime
) -> Conversation:
    """The owner's single continuous thread. Adopts the most recently used personal conversation
    the first time (so existing history flows into it), otherwise creates one."""
    c = session.scalar(
        select(Conversation).where(Conversation.owner_id == owner_id, Conversation.is_primary)
    )
    if c is not None:
        if c.archived_at is not None:
            c.archived_at = None
        return c
    personal = scope.by_slug.get("personal") or next(iter(scope.ids))
    c = session.scalar(
        select(Conversation)
        .where(
            Conversation.owner_id == owner_id,
            Conversation.domain_id == personal,
            Conversation.archived_at.is_(None),
        )
        .order_by(Conversation.updated_at.desc())
        .limit(1)
        .with_for_update()
    )
    if c is None:
        c = Conversation(
            id=uuid.uuid4(),
            owner_id=owner_id,
            domain_id=personal,
            title="Della",
            created_at=now,
            updated_at=now,
            version=1,
        )
        session.add(c)
    c.is_primary = True
    c.title = "Della"
    session.flush()
    return c


def post_assistant_message(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    body: str,
    provider: str,
    now: datetime,
) -> Message:
    """A finished message from Della in the owner's thread that is not a reply to a turn (e.g.
    the morning brief). Written complete; no run, no model call, no proposal."""
    conv = primary_conversation(session, owner_id=owner_id, scope=scope, now=now)
    m = Message(
        owner_id=owner_id,
        domain_id=conv.domain_id,
        conversation_id=conv.id,
        role="assistant",
        body=body,
        status="completed",
        model_provider=provider,
        is_mock=False,
        created_at=now,
        updated_at=now,
    )
    session.add(m)
    conv.updated_at = now
    conv.last_message_preview = body[:200]
    session.flush()
    return m


def thread_messages(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    before_seq: int | None,
    after_seq: int | None,
    limit: int,
) -> tuple[list[Message], int | None]:
    """One contiguous history across all of the owner's conversations (earlier separate chats
    appear as older messages), filtered to the caller's domains."""
    q = select(Message).where(
        Message.owner_id == owner_id,
        Message.domain_id.in_(scope.ids),
        Message.conversation_id.is_not(None),
    )
    if after_seq is not None:
        rows = list(
            session.scalars(q.where(Message.seq > after_seq).order_by(Message.seq).limit(limit))
        )
        return rows, (rows[-1].seq if rows else after_seq)
    if before_seq is not None:
        q = q.where(Message.seq < before_seq)
    rows = list(session.scalars(q.order_by(Message.seq.desc()).limit(limit)))
    rows.reverse()
    return rows, (rows[0].seq if rows and len(rows) == limit else None)


def list_conversations(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    include_archived: bool,
    limit: int,
    cursor: str | None,
) -> tuple[list[Conversation], str | None]:
    q = select(Conversation).where(
        Conversation.owner_id == owner_id, Conversation.domain_id.in_(scope.ids)
    )
    if not include_archived:
        q = q.where(Conversation.archived_at.is_(None))
    if cursor:
        try:
            ts_s, id_s = cursor.split("_", 1)
            ts, cid = datetime.fromisoformat(ts_s.replace(" ", "+")), uuid.UUID(id_s)
        except ValueError as exc:
            raise ValidationFailed("Invalid cursor.", code="invalid_cursor") from exc
        q = q.where(
            (Conversation.updated_at < ts)
            | ((Conversation.updated_at == ts) & (Conversation.id < cid))
        )
    rows = list(
        session.scalars(
            q.order_by(Conversation.updated_at.desc(), Conversation.id.desc()).limit(limit + 1)
        )
    )
    nxt = None
    if len(rows) > limit:
        rows = rows[:limit]
        nxt = f"{rows[-1].updated_at.isoformat()}_{rows[-1].id}"
    return rows, nxt


def patch_conversation(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    conversation_id: uuid.UUID,
    expected_version: int | None,
    title: str | None,
    archived: bool | None,
    now: datetime,
) -> Conversation:
    c = get_conversation(session, owner_id, scope, conversation_id, for_update=True)
    if expected_version is not None and expected_version != c.version:
        raise Conflict(
            "This conversation changed elsewhere.",
            code="version_conflict",
            details={"current": serialize_conversation(c, scope)},
        )
    if title is not None:
        if not title.strip():
            raise ValidationFailed("Title must not be empty.", code="title_required")
        c.title = title.strip()[:200]
    if archived is not None:
        c.archived_at = now if archived else None
    c.version += 1
    c.updated_at = now
    return c


# ----------------------------------------------------------------------------- messages


def attachments_by_message(
    session: Session, message_ids: list[uuid.UUID], scope: DomainScope
) -> dict[uuid.UUID, list[dict[str, Any]]]:
    if not message_ids:
        return {}
    rows = session.execute(
        select(MessageAttachment.message_id, Artifact)
        .join(Artifact, Artifact.id == MessageAttachment.artifact_id)
        .where(MessageAttachment.message_id.in_(message_ids))
        .order_by(MessageAttachment.ordinal)
    ).all()
    out: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for mid, art in rows:
        out.setdefault(mid, []).append(art_svc.serialize(art, scope))
    return out


def serialize_message(
    m: Message, scope: DomainScope, attachments: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return {
        "id": str(m.id),
        "seq": m.seq,
        "conversation_id": str(m.conversation_id),
        "role": m.role,
        "body": m.body,
        "status": m.status,
        "domain": scope.slug_for(m.domain_id),
        "client_message_id": str(m.client_message_id) if m.client_message_id else None,
        "reply_to_id": str(m.reply_to_id) if m.reply_to_id else None,
        "run_id": str(m.run_id) if m.run_id else None,
        "is_mock": m.is_mock,
        "model_provider": m.model_provider,
        "proposal": m.proposal_json,
        "proposal_state": m.proposal_state,
        "sources": m.sources_json or [],
        "attachments": attachments or [],
        "created_at": m.created_at.isoformat(),
        "pinned": m.pinned_at is not None,
        "reaction": m.reaction,
        "ref_task_id": str(m.ref_task_id) if m.ref_task_id else None,
    }


# ------------------------------------------------------------- search, pins, tapbacks

REACTIONS = ("heart", "thumbs_up", "thumbs_down", "haha", "exclaim", "question", "check")


def _owned_message(
    session: Session, owner_id: uuid.UUID, scope: DomainScope, message_id: uuid.UUID
) -> Message:
    m = session.get(Message, message_id, with_for_update=True)
    if m is None or m.owner_id != owner_id or m.domain_id not in scope.ids:
        raise NotFound("Message not found.")
    return m


def search_thread(
    session: Session, *, owner_id: uuid.UUID, scope: DomainScope, q: str, limit: int
) -> list[Message]:
    """Case-insensitive substring search over the owner's messages (newest first)."""
    term = q.strip()
    if not term:
        return []
    like = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    return list(
        session.scalars(
            select(Message)
            .where(
                Message.owner_id == owner_id,
                Message.domain_id.in_(scope.ids),
                Message.role.in_(("user", "assistant")),
                Message.body.ilike(like, escape="\\"),
            )
            .order_by(Message.seq.desc())
            .limit(limit)
        )
    )


def pinned_messages(session: Session, *, owner_id: uuid.UUID, scope: DomainScope) -> list[Message]:
    return list(
        session.scalars(
            select(Message)
            .where(
                Message.owner_id == owner_id,
                Message.domain_id.in_(scope.ids),
                Message.pinned_at.is_not(None),
            )
            .order_by(Message.pinned_at.desc())
            .limit(50)
        )
    )


def set_pin(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    message_id: uuid.UUID,
    pinned: bool,
    now: datetime,
) -> Message:
    m = _owned_message(session, owner_id, scope, message_id)
    if pinned and m.pinned_at is None:
        m.pinned_at = now
    elif not pinned:
        m.pinned_at = None
    session.flush()
    return m


def set_reaction(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    message_id: uuid.UUID,
    reaction: str | None,
) -> Message:
    if reaction is not None and reaction not in REACTIONS:
        raise ValidationFailed("Unknown reaction.", code="invalid_reaction")
    m = _owned_message(session, owner_id, scope, message_id)
    m.reaction = reaction
    session.flush()
    return m


def conversation_messages(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    conversation_id: uuid.UUID,
    before_seq: int | None,
    after_seq: int | None,
    limit: int,
) -> tuple[list[Message], int | None]:
    get_conversation(session, owner_id, scope, conversation_id)
    q = select(Message).where(
        Message.conversation_id == conversation_id,
        Message.owner_id == owner_id,
        Message.domain_id.in_(scope.ids),
    )
    if after_seq is not None:
        rows = list(
            session.scalars(q.where(Message.seq > after_seq).order_by(Message.seq).limit(limit))
        )
        return rows, (rows[-1].seq if rows else after_seq)
    if before_seq is not None:
        q = q.where(Message.seq < before_seq)
    rows = list(session.scalars(q.order_by(Message.seq.desc()).limit(limit)))
    rows.reverse()
    return rows, (rows[0].seq if rows and len(rows) == limit else None)


# ----------------------------------------------------------------------------- turns


def _existing_turn(
    session: Session, owner_id: uuid.UUID, client_event_id: uuid.UUID
) -> dict[str, Any] | None:
    msg = session.scalar(
        select(Message).where(
            Message.owner_id == owner_id, Message.client_message_id == client_event_id
        )
    )
    if msg is None:
        return None
    run = session.scalar(select(AIRun).where(AIRun.user_message_id == msg.id))
    if run is None:
        raise Conflict(
            "This message was already saved without a reply run.", code="client_event_reused"
        )
    return turn_receipt(run)


def turn_receipt(run: AIRun) -> dict[str, Any]:
    return {
        "conversation_id": str(run.conversation_id),
        "user_message_id": str(run.user_message_id),
        "assistant_message_id": str(run.assistant_message_id),
        "run_id": str(run.id),
        "run_state": run.state,
        "model": run.model_id,
        "provider": run.provider,
        "stream_path": f"/v1/chat/runs/{run.id}/events",
    }


def add_event(
    session: Session, run: AIRun, type_: str, payload: dict[str, Any], now: datetime
) -> int:
    run.last_event_seq += 1
    session.add(
        AIRunEvent(
            run_id=run.id, seq=run.last_event_seq, type=type_, payload_json=payload, created_at=now
        )
    )
    return run.last_event_seq


def submit_turn(
    session: Session,
    settings: Settings,
    *,
    owner_id: uuid.UUID,
    device_id: uuid.UUID,
    scope: DomainScope,
    now: datetime,
    conversation_id: uuid.UUID | None,
    client_event_id: uuid.UUID,
    text: str,
    attachment_ids: list[uuid.UUID],
    lane: Lane,
    domain: str,
) -> dict[str, Any]:
    budget.lock_owner(session, owner_id)  # first lock taken: consistent order, no deadlocks
    existing = _existing_turn(session, owner_id, client_event_id)
    if existing is not None:
        return existing
    text = text.strip()
    if len(text) > MAX_TEXT:
        raise ValidationFailed(
            f"Messages are limited to {MAX_TEXT:,} characters.", code="text_too_long"
        )
    if not text and not attachment_ids:
        raise ValidationFailed("Write a message or attach something.", code="empty_turn")
    if len(attachment_ids) > settings.max_attachments_per_turn:
        raise ValidationFailed(
            f"Attach at most {settings.max_attachments_per_turn} files.",
            code="too_many_attachments",
        )
    if len(set(attachment_ids)) != len(attachment_ids):
        raise ValidationFailed("Duplicate attachment.", code="duplicate_attachment")

    caps = resolve_model(settings, lane)  # typed provider_not_configured before anything is saved

    if conversation_id is not None:
        conv = get_conversation(session, owner_id, scope, conversation_id, for_update=True)
        if conv.archived_at is not None:
            raise Conflict("This conversation is archived.", code="conversation_archived")
    elif domain == "personal":
        # No conversation given: the message joins the owner's single continuous thread.
        conv = primary_conversation(session, owner_id=owner_id, scope=scope, now=now)
    else:
        conv = create_conversation(
            session,
            owner_id=owner_id,
            scope=scope,
            domain=domain,
            title=(text[:60] or "Attachment"),
            now=now,
        )

    arts = [art_svc.get_scoped(session, owner_id, scope, aid) for aid in attachment_ids]
    for a in arts:
        if a.domain_id != conv.domain_id:
            raise ValidationFailed(
                "Attachments must be in the same security domain as the conversation.",
                code="attachment_domain_mismatch",
            )
    art_svc.require_ready(arts)
    images = [a for a in arts if a.kind == "image"]
    if images and not caps.vision:
        raise ModelCapabilityError(
            f"The configured model ({caps.model_id}) can't read images. No request was sent.",
            details={"model": caps.model_id, "capability": "vision"},
        )

    bucket = f"turns:{owner_id}"
    ratelimit.check(session, bucket, now, limit=settings.turns_per_minute, window_seconds=60)
    ratelimit.hit(session, bucket, now)

    active = session.scalar(
        select(func.count())
        .select_from(AIRun)
        .where(AIRun.owner_id == owner_id, AIRun.state.in_(ACTIVE_STATES))
    )
    if (active or 0) >= settings.max_concurrent_ai_runs:
        raise TooManyActiveRuns(
            "Della is still answering another message. Try again when it finishes.",
            details={"active_runs": active},
        )

    est_in = estimate_input_tokens(settings, text, arts)
    est_out = min(settings.max_chat_output_tokens, caps.max_output_tokens)
    estimate = estimate_usd(caps, est_in, est_out)

    run_id = uuid.uuid4()
    ledger = budget.reserve(
        session,
        settings,
        owner_id=owner_id,
        now=now,
        amount=estimate,
        kind="chat",
        provider=caps.provider,
        model_id=caps.model_id,
        pricing_version=caps.pricing_version,
    )

    event = IngestionEvent(
        owner_id=owner_id,
        domain_id=conv.domain_id,
        channel="chat",
        external_key=f"{device_id}:{client_event_id}",
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
        occurred_at=now,
        received_at=now,
        processing_state="queued",
        trace_id=get_trace_id(),
    )
    session.add(event)
    session.flush()
    user_msg = Message(
        owner_id=owner_id,
        domain_id=conv.domain_id,
        conversation_id=conv.id,
        role="user",
        body=text or "(attachment)",
        device_id=device_id,
        client_message_id=client_event_id,
        ingestion_event_id=event.id,
        status="completed",
        run_id=run_id,
        created_at=now,
    )
    session.add(user_msg)
    session.flush()
    for i, a in enumerate(arts):
        session.add(MessageAttachment(message_id=user_msg.id, artifact_id=a.id, ordinal=i))
    reply = Message(
        owner_id=owner_id,
        domain_id=conv.domain_id,
        conversation_id=conv.id,
        role="assistant",
        body="",
        reply_to_id=user_msg.id,
        status="pending",
        model_provider=caps.provider,
        is_mock=caps.provider == "mock",
        run_id=run_id,
        created_at=now,
        updated_at=now,
    )
    session.add(reply)
    session.flush()
    run = AIRun(
        id=run_id,
        owner_id=owner_id,
        conversation_id=conv.id,
        user_message_id=user_msg.id,
        assistant_message_id=reply.id,
        provider=caps.provider,
        model_id=caps.model_id,
        lane=lane,
        state="queued",
        estimated_cost_usd=estimate,
        created_at=now,
        last_event_seq=0,
        trace_id=get_trace_id(),
    )
    session.add(run)
    session.flush()
    ledger.run_id = run.id
    add_event(
        session,
        run,
        "run_queued",
        {"run_id": str(run.id), "model": caps.model_id, "is_mock": caps.provider == "mock"},
        now,
    )
    queue.enqueue(
        session,
        kind=GENERATE_JOB,
        payload={"run_id": str(run.id)},
        run_at=now,
        idempotency_key=f"ai-run:{run.id}",
        now=now,
        max_attempts=3,
        priority=4,
    )
    conv.updated_at = now
    conv.last_message_preview = (text or "Attachment")[:200]
    conv.version += 1
    audit.record(
        session,
        now=now,
        action="chat.turn.submit",
        result_code="ok",
        owner_id=owner_id,
        actor_kind="device",
        actor_id=str(device_id),
        object_kind="ai_run",
        object_id=run.id,
        metadata={"attachments": len(arts), "lane": lane, "model": caps.model_id},
    )
    return turn_receipt(run)


# ----------------------------------------------------------------------------- runs


def get_run(
    session: Session,
    owner_id: uuid.UUID,
    scope: DomainScope,
    run_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> AIRun:
    q = (
        select(AIRun)
        .join(Conversation, Conversation.id == AIRun.conversation_id)
        .where(
            AIRun.id == run_id, AIRun.owner_id == owner_id, Conversation.domain_id.in_(scope.ids)
        )
    )
    if for_update:
        q = q.with_for_update(of=AIRun)
    run = session.scalar(q)
    if run is None:
        raise NotFound("Run not found.")
    return run


def run_status(session: Session, run: AIRun, scope: DomainScope) -> dict[str, Any]:
    reply = session.get(Message, run.assistant_message_id)
    assert reply is not None
    return {
        "run_id": str(run.id),
        "state": run.state,
        "model": run.model_id,
        "provider": run.provider,
        "is_mock": run.provider == "mock",
        "conversation_id": str(run.conversation_id),
        "assistant_message": serialize_message(reply, scope),
        "last_event_seq": run.last_event_seq,
        "context_limited": run.context_limited,
        "usage": {
            "input_tokens": run.input_tokens,
            "output_tokens": run.output_tokens,
            "estimated_usd": str(run.estimated_cost_usd),
            "final_usd": str(run.final_cost_usd) if run.final_cost_usd is not None else None,
            "usage_source": run.usage_source,
        },
        "error": {"code": run.error_class, "message": run.error_safe_message}
        if run.error_class
        else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


def request_cancel(session: Session, run: AIRun, now: datetime) -> AIRun:
    """Idempotent. A finished run is reported as-is and never relabelled `cancelled`."""
    if run.state in TERMINAL_STATES or run.state == "cancel_requested":
        return run
    if run.state == "queued":
        # Not started: no provider call has happened. Cancel immediately.
        from della.llm.generation import finalize_cancelled_before_start

        finalize_cancelled_before_start(session, run, now)
        return run
    run.state = "cancel_requested"
    add_event(session, run, "cancel_requested", {}, now)
    return run


def events_after(
    session: Session, run_id: uuid.UUID, after: int, limit: int = 500
) -> list[AIRunEvent]:
    return list(
        session.scalars(
            select(AIRunEvent)
            .where(AIRunEvent.run_id == run_id, AIRunEvent.seq > after)
            .order_by(AIRunEvent.seq)
            .limit(limit)
        )
    )
