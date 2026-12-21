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

from sqlalchemy.orm import Session, sessionmaker

from della.config import Settings
from della.db import transaction
from della.domain.reminders import OPEN_STATES
from della.models import NotificationAttempt, ReminderInstance, Task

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
    }


# Job kinds that may call slow/paid external services run on the separate ai-worker.
AI_KINDS = ("ai.generate", "artifact.extract_pdf", "transcription.run")
