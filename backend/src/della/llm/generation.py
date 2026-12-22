"""`ai.generate` job: stream a provider response into persisted, replayable run events.

Invariants
* The provider is called at most once per run. A reclaimed job (worker crash/restart) that finds
  the run already `running` marks it `interrupted`; it never regenerates (unknown-outcome calls
  may already be billed).
* No DB transaction is open while the provider streams. Text is flushed in batches
  (time/size based) with the assistant message body updated in the same transaction as the event.
* A message is `completed` only after the stream ended successfully and the final text committed.
* Cancellation is cooperative: checked at every flush; the HTTP stream is closed on cancel.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from della.db import transaction
from della.domain.chat import add_event
from della.jobs.handlers import JobContext, TerminalError
from della.llm import budget, proposals
from della.llm.chat import (
    ChatProvider,
    ProposalCandidate,
    ProviderError,
    ProviderEvent,
    StreamFinished,
    TextDelta,
    UsageUpdate,
)
from della.llm.context import build
from della.llm.providers import get_chat_provider
from della.llm.registry import ModelNotSupported, estimate_usd, lookup
from della.models import AIRun, AIUsageLedger, Conversation, IngestionEvent, Message

log = logging.getLogger("della.ai")

FLUSH_SECONDS = 0.25
FLUSH_CHARS = 400

ProviderFactory = Callable[[], ChatProvider]


def _ledger(session: Session, run: AIRun) -> AIUsageLedger | None:
    return session.scalar(
        select(AIUsageLedger).where(AIUsageLedger.run_id == run.id).with_for_update()
    )


def _finish(
    session: Session, run: AIRun, reply: Message, now: datetime, *, state: str, message_status: str
) -> None:
    run.state, run.finished_at = state, now
    reply.status, reply.updated_at = message_status, now
    user = session.get(Message, run.user_message_id)
    if user is not None and user.ingestion_event_id is not None:
        ev = session.get(IngestionEvent, user.ingestion_event_id)
        if ev is not None:
            ev.processing_state = "complete" if state == "completed" else "retryable_failure"
    conv = session.get(Conversation, run.conversation_id)
    if conv is not None and reply.body:
        conv.last_message_preview = reply.body[:200]
        conv.updated_at = now


def finalize_cancelled_before_start(session: Session, run: AIRun, now: datetime) -> None:
    reply = session.get(Message, run.assistant_message_id, with_for_update=True)
    assert reply is not None
    _finish(session, run, reply, now, state="cancelled", message_status="cancelled")
    ledger = _ledger(session, run)
    if ledger is not None:
        budget.release(ledger, now)
    add_event(session, run, "run_cancelled", {"before_start": True}, now)


def _settle_unknown(
    session: Session, settings: Any, run: AIRun, now: datetime, partial_chars: int
) -> None:
    """Provider may have billed; keep a conservative estimate and say it's an estimate."""
    ledger = _ledger(session, run)
    if ledger is None:
        return
    try:
        caps = lookup(run.model_id, settings)
    except ModelNotSupported:
        budget.settle(ledger, now, actual=ledger.reserved_usd, source="estimate")
        return
    approx_out = max(1, partial_chars // 4)
    est = min(
        ledger.reserved_usd,
        estimate_usd(caps, ledger.input_tokens or 0, approx_out) + ledger.reserved_usd / 2,
    )
    budget.settle(ledger, now, actual=est, source="estimate", output_tokens=approx_out)
    run.final_cost_usd, run.usage_source = est, "estimate"


def generate(
    ctx: JobContext, payload: dict[str, Any], provider_factory: ProviderFactory | None = None
) -> None:
    try:
        run_id = uuid.UUID(str(payload["run_id"]))
    except (KeyError, ValueError) as exc:
        raise TerminalError("malformed payload") from exc

    with transaction(ctx.factory) as s:
        run = s.get(AIRun, run_id, with_for_update=True)
        if run is None:
            raise TerminalError("run missing")
        reply = s.get(Message, run.assistant_message_id, with_for_update=True)
        assert reply is not None
        now = ctx.now()
        if run.state in ("completed", "failed", "interrupted", "cancelled", "budget_rejected"):
            return
        if run.state == "cancel_requested":
            _finish(s, run, reply, now, state="cancelled", message_status="cancelled")
            ledger = _ledger(s, run)
            if ledger is not None:
                budget.release(ledger, now)
            add_event(s, run, "run_cancelled", {"before_start": True}, now)
            return
        if run.state == "running":
            # A previous attempt started the provider call and then died. Never call again.
            run.error_class = "worker_restarted"
            run.error_safe_message = (
                "Della was interrupted while answering. Your message is "
                "saved; tap Retry to ask again."
            )
            _finish(
                s,
                run,
                reply,
                now,
                state="interrupted",
                message_status="interrupted" if reply.body else "failed",
            )
            _settle_unknown(s, ctx.settings, run, now, len(reply.body))
            add_event(
                s,
                run,
                "run_failed",
                {
                    "code": "worker_restarted",
                    "retryable": True,
                    "message": run.error_safe_message,
                    "partial_text": bool(reply.body),
                },
                now,
            )
            return
        caps = lookup(run.model_id, ctx.settings)
        built = build(s, ctx.settings, run, caps, now)
        run.state, run.started_at, run.context_limited = "running", now, built.context_limited
        reply.status, reply.sources_json = "processing", built.sources
        add_event(
            s,
            run,
            "run_started",
            {
                "model": run.model_id,
                "context_limited": built.context_limited,
                "sources": built.sources,
            },
            now,
        )
        request = built.request

    provider = (provider_factory or (lambda: get_chat_provider(ctx.settings)))()
    _stream(ctx, run_id, request.model, provider.stream_chat(request))


def _stream(ctx: JobContext, run_id: uuid.UUID, caps: Any, events: Iterator[ProviderEvent]) -> None:
    pending: list[str] = []
    pending_chars = 0
    last_flush = time.monotonic()
    usage: UsageUpdate | None = None
    proposal: dict[str, Any] | None = None
    proposal_rejected = False
    finished: StreamFinished | None = None
    cancelled = False
    total_chars = 0

    def flush(force: bool = False) -> bool:
        """Persist buffered text; returns True if cancellation was requested."""
        nonlocal pending, pending_chars, last_flush
        if (
            not force
            and pending_chars < FLUSH_CHARS
            and time.monotonic() - last_flush < FLUSH_SECONDS
        ):
            return False
        with transaction(ctx.factory) as s:
            run = s.get(AIRun, run_id, with_for_update=True)
            assert run is not None
            stop = run.state == "cancel_requested"
            if pending and not stop:  # text arriving after Stop is discarded, never shown
                text = "".join(pending)
                reply = s.get(Message, run.assistant_message_id, with_for_update=True)
                assert reply is not None
                reply.body += text
                reply.updated_at = ctx.now()
                add_event(s, run, "text_delta", {"text": text}, ctx.now())
        pending, pending_chars, last_flush = [], 0, time.monotonic()
        ctx.extend_lease()
        return stop

    try:
        for ev in events:
            if isinstance(ev, TextDelta):
                pending.append(ev.text)
                pending_chars += len(ev.text)
                total_chars += len(ev.text)
                if flush():
                    cancelled = True
                    break
            elif isinstance(ev, UsageUpdate):
                usage = ev
            elif isinstance(ev, ProposalCandidate):
                validated = proposals.validate(ev.payload, "")
                if validated is None:
                    proposal_rejected = True
                else:
                    proposal = validated
            elif isinstance(ev, StreamFinished):
                finished = ev
    except ProviderError as err:
        _fail(ctx, run_id, pending, err.code, err.safe_message, err.retryable, total_chars)
        return
    finally:
        close = getattr(events, "close", None)
        if close is not None:
            close()  # closes the provider HTTP stream if we stopped early

    if cancelled or flush(force=True):
        _cancelled(ctx, run_id, total_chars)
        return
    if finished is None:
        _fail(
            ctx,
            run_id,
            [],
            "provider_stream_incomplete",
            "The AI provider's response ended unexpectedly.",
            True,
            total_chars,
        )
        return
    if finished.stop_reason == "refusal" and total_chars == 0:
        _fail(
            ctx,
            run_id,
            [],
            "provider_refused",
            "The model declined to answer this request.",
            False,
            total_chars,
        )
        return
    if total_chars == 0 and proposal is None:
        _fail(
            ctx,
            run_id,
            [],
            "empty_response",
            "The model returned an empty answer.",
            True,
            total_chars,
        )
        return
    _complete(ctx, run_id, caps, usage, proposal, proposal_rejected, finished)


def _complete(
    ctx: JobContext,
    run_id: uuid.UUID,
    caps: Any,
    usage: UsageUpdate | None,
    proposal: dict[str, Any] | None,
    proposal_rejected: bool,
    finished: StreamFinished,
) -> None:
    with transaction(ctx.factory) as s:
        now = ctx.now()
        run = s.get(AIRun, run_id, with_for_update=True)
        assert run is not None
        reply = s.get(Message, run.assistant_message_id, with_for_update=True)
        assert reply is not None
        if proposal is not None and proposal.get("type") == "task_update_proposal":
            proposal = proposals.enrich_task_update(s, proposal, run.owner_id, reply.domain_id)
        if proposal is not None:
            if not reply.body:
                reply.body = proposal.get("text") or "Here's a proposal for you to confirm."
            proposal["text"] = reply.body[:2000]
            reply.proposal_json, reply.proposal_state = proposal, "proposed"
        if finished.stop_reason == "max_tokens":
            reply.body += "\n\n[Answer cut off at the configured length limit.]"
        ledger = _ledger(s, run)
        if usage is not None:
            cost = estimate_usd(caps, usage.input_tokens, usage.output_tokens)
            run.input_tokens, run.output_tokens = usage.input_tokens, usage.output_tokens
            run.final_cost_usd, run.usage_source = (
                cost,
                ("mock" if run.provider == "mock" else "provider_final"),
            )
            if ledger is not None:
                budget.settle(
                    ledger,
                    now,
                    actual=cost,
                    source="provider_final",
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                )
            add_event(
                s,
                run,
                "usage_update",
                {
                    "input_tokens": usage.input_tokens,
                    "output_tokens": usage.output_tokens,
                    "estimated_usd": str(cost),
                    "usage_source": run.usage_source,
                },
                now,
            )
        elif ledger is not None:
            budget.settle(ledger, now, actual=ledger.reserved_usd, source="unavailable")
            run.final_cost_usd, run.usage_source = ledger.reserved_usd, "unavailable"
        run.provider_request_id = (finished.provider_request_id or "")[:120] or None
        if proposal_rejected:
            add_event(
                s,
                run,
                "proposal_rejected",
                {"reason": "The model's suggestion was incomplete or ambiguous."},
                now,
            )
        _finish(s, run, reply, now, state="completed", message_status="completed")
        add_event(
            s,
            run,
            "run_completed",
            {
                "assistant_message_id": str(reply.id),
                "final_text": reply.body,
                "proposal": reply.proposal_json,
                "stop_reason": finished.stop_reason,
            },
            now,
        )
    log.info("ai run completed", extra={"run_id": str(run_id)})


def _fail(
    ctx: JobContext,
    run_id: uuid.UUID,
    pending: list[str],
    code: str,
    message: str,
    retryable: bool,
    total_chars: int,
) -> None:
    with transaction(ctx.factory) as s:
        now = ctx.now()
        run = s.get(AIRun, run_id, with_for_update=True)
        assert run is not None
        reply = s.get(Message, run.assistant_message_id, with_for_update=True)
        assert reply is not None
        if pending:
            text = "".join(pending)
            reply.body += text
            add_event(s, run, "text_delta", {"text": text}, now)
        partial = bool(reply.body)
        run.error_class, run.error_safe_message = code, message[:300]
        _finish(
            s,
            run,
            reply,
            now,
            state="interrupted" if partial else "failed",
            message_status="interrupted" if partial else "failed",
        )
        ledger = _ledger(s, run)
        not_billed = (
            code
            in (
                "provider_auth_failed",
                "provider_permission_denied",
                "model_not_found",
                "provider_rate_limited",
                "provider_rejected_request",
            )
            and not partial
        )
        if ledger is not None:
            if not_billed:
                budget.release(ledger, now)
                run.final_cost_usd, run.usage_source = Decimal(0), "provider_final"
            else:
                _settle_unknown(s, ctx.settings, run, now, total_chars)
        add_event(
            s,
            run,
            "run_failed",
            {"code": code, "retryable": retryable, "message": message, "partial_text": partial},
            now,
        )
    log.warning("ai run failed", extra={"run_id": str(run_id), "error_code": code})


def _cancelled(ctx: JobContext, run_id: uuid.UUID, total_chars: int) -> None:
    with transaction(ctx.factory) as s:
        now = ctx.now()
        run = s.get(AIRun, run_id, with_for_update=True)
        assert run is not None
        reply = s.get(Message, run.assistant_message_id, with_for_update=True)
        assert reply is not None
        _finish(s, run, reply, now, state="cancelled", message_status="cancelled")
        _settle_unknown(s, ctx.settings, run, now, total_chars)
        add_event(s, run, "run_cancelled", {"partial_text": bool(reply.body)}, now)
