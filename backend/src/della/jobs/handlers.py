"""Job handlers. Each runs *outside* the lease transaction and opens its own short transaction.

There is no live push provider: the iPhone's own local notifications are the alert channel.
`reminder.fire` only records that a reminder's time passed on the server (plus an internal test
sink when DELLA_NOTIFICATION_SINK=mock). It never reports a device notification."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from della.config import Settings
from della.db import transaction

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
    job_id: uuid.UUID | None = None
    worker_id: str | None = None

    def extend_lease(self) -> None:
        """Long handlers call this periodically so their lease isn't reclaimed mid-work."""
        if self.job_id is None or self.worker_id is None:
            return
        from della.jobs import queue

        with transaction(self.factory) as s:
            queue.extend_lease(
                s, self.job_id, self.worker_id, self.now(), self.settings.job_lease_seconds
            )


Handler = Callable[[JobContext, dict[str, Any]], None]


def reminder_fire(ctx: JobContext, payload: dict[str, Any]) -> None:
    """The reminder's time arrived. Re-checks the instance and task first: a job for a reminder
    that was superseded/acknowledged/completed meanwhile finishes as an audited no-op."""
    from della.reminders.service import ReminderConfig, fire_due

    try:
        rid = uuid.UUID(str(payload["reminder_instance_id"]))
    except (KeyError, ValueError) as exc:
        raise TerminalError("malformed reminder payload") from exc
    with transaction(ctx.factory) as s:
        reason = fire_due(s, rid, ctx.now(), ReminderConfig.from_settings(ctx.settings))
    if reason == "missing":
        raise TerminalError("reminder instance missing")
    log.info("reminder job processed", extra={"reminder_id": str(rid), "reason_code": reason})


def calendar_sync(ctx: JobContext, payload: dict[str, Any]) -> None:
    """Google Calendar read sync. External network call: runs on the slow (ai) worker queue."""
    from della.integrations import google_calendar as gc

    try:
        account_id = uuid.UUID(str(payload["account_id"]))
    except (KeyError, ValueError) as exc:
        raise TerminalError("malformed calendar payload") from exc
    try:
        with transaction(ctx.factory) as s:
            result = gc.sync_account(s, ctx.settings, account_id, ctx.now())
    except gc.Transient as exc:
        raise RetryableError(str(exc)) from exc
    log.info(
        "calendar sync",
        extra={"account_id": str(account_id), **{k: str(v) for k, v in result.items()}},
    )


def legacy_chat_respond(ctx: JobContext, payload: dict[str, Any]) -> None:
    """Gate A `chat.respond` jobs still queued at upgrade time: replies now come from ai runs."""
    log.info("legacy chat.respond job ignored (superseded by ai.generate)")


def get_handlers() -> dict[str, Handler]:
    # Imported lazily: these modules import JobContext from here.
    from della.llm.generation import generate
    from della.llm.transcription import run_transcription
    from della.media.pdf import extract_pdf

    return {
        "reminder.fire": reminder_fire,
        "chat.respond": legacy_chat_respond,
        "ai.generate": generate,
        "artifact.extract_pdf": extract_pdf,
        "transcription.run": run_transcription,
        "calendar.sync": calendar_sync,
    }


# Job kinds that may call slow/paid external services run on the separate ai-worker.
AI_KINDS = ("ai.generate", "artifact.extract_pdf", "transcription.run", "calendar.sync")
