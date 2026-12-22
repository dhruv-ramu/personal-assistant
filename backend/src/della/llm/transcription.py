"""Voice-note transcription: provider adapters, deduplicated jobs, budget reservation.

Providers
* `disabled` (default): requests are refused with `transcription_not_configured`; audio is kept.
* `mock`: deterministic, clearly-labelled text for tests and demos. Never presented as real.
* `openai`: OpenAI Audio Transcriptions over HTTPS (multipart). Requires OPENAI_API_KEY,
  DELLA_TRANSCRIPTION_MODEL_ID and DELLA_TRANSCRIPTION_USD_PER_MINUTE (price must be verified by the
  owner). **NOT VERIFIED live** in this repository; contract-tested with a mocked transport.

An Anthropic chat key does not enable transcription.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from della.audit import log as audit
from della.config import Settings
from della.core.errors import AppError, ValidationFailed
from della.db import transaction
from della.domain.domains import DomainScope
from della.jobs import queue
from della.jobs.handlers import JobContext, TerminalError
from della.llm import budget
from della.media import artifacts as art_svc
from della.media.blobs import BlobStore
from della.models import AIUsageLedger, TranscriptionJob

TRANSCRIBE_JOB = "transcription.run"
OPENAI_URL = "https://api.openai.com/v1/audio/transcriptions"


class TranscriptionNotConfigured(AppError):
    status_code = 503
    code = "transcription_not_configured"


@dataclass(frozen=True)
class TranscriptResult:
    text: str
    segments: list[dict[str, Any]]


class TranscriptionError(Exception):
    def __init__(self, code: str, message: str, retryable: bool) -> None:
        super().__init__(code)
        self.code, self.message, self.retryable = code, message, retryable


class Transcriber(Protocol):
    name: str
    is_mock: bool

    def transcribe(
        self, audio: bytes, filename: str, mime: str, model: str
    ) -> TranscriptResult: ...


class MockTranscriber:
    name = "mock"
    is_mock = True

    def transcribe(self, audio: bytes, filename: str, mime: str, model: str) -> TranscriptResult:
        return TranscriptResult(
            f"[Mock transcript — no speech recognition ran] Voice note “{filename}”, "
            f"{len(audio)} bytes.",
            [],
        )


class OpenAITranscriber:
    name = "openai"
    is_mock = False

    def __init__(self, api_key: str, client: httpx.Client | None = None) -> None:
        self._key = api_key
        self._client = client or httpx.Client(timeout=httpx.Timeout(120.0, connect=10.0))

    def transcribe(self, audio: bytes, filename: str, mime: str, model: str) -> TranscriptResult:
        try:
            r = self._client.post(
                OPENAI_URL,
                headers={"Authorization": f"Bearer {self._key}"},
                data={"model": model, "response_format": "json"},
                files={"file": (filename, audio, mime)},
            )
        except httpx.TimeoutException as exc:
            raise TranscriptionError("provider_timeout", "Transcription timed out.", True) from exc
        except httpx.HTTPError as exc:
            raise TranscriptionError(
                "provider_unavailable", "Could not reach the transcription service.", True
            ) from exc
        if r.status_code == 401:
            raise TranscriptionError(
                "provider_auth_failed",
                "The transcription service rejected the server's key.",
                False,
            )
        if r.status_code == 429:
            raise TranscriptionError(
                "provider_rate_limited", "Transcription is rate limited. Try again later.", True
            )
        if r.status_code >= 500:
            raise TranscriptionError(
                "provider_unavailable", "The transcription service had an error.", True
            )
        if r.status_code >= 400:
            raise TranscriptionError(
                "provider_rejected_request", "The transcription service rejected this audio.", False
            )
        try:
            body = r.json()
            text = str(body["text"])
        except (ValueError, KeyError, TypeError) as exc:
            raise TranscriptionError(
                "provider_malformed_response", "Unexpected transcription response.", False
            ) from exc
        return TranscriptResult(text, list(body.get("segments") or []))


def configured(settings: Settings) -> tuple[str, str]:
    """(provider, model) or raise with the exact missing setting."""
    p = settings.transcription_provider
    if p == "disabled":
        raise TranscriptionNotConfigured(
            "Transcription is not configured. Your voice note is saved and can be played; you "
            "can type what it says instead.",
            details={"setup": "docs/voice_and_media.md"},
        )
    if p == "mock":
        return "mock", "mock-transcriber"
    if settings.openai_api_key is None or not settings.openai_api_key.get_secret_value():
        raise TranscriptionNotConfigured("Transcription needs OPENAI_API_KEY on the server.")
    if not settings.transcription_model_id:
        raise TranscriptionNotConfigured("Set DELLA_TRANSCRIPTION_MODEL_ID on the server.")
    if settings.transcription_usd_per_minute is None:
        raise TranscriptionNotConfigured(
            "Set DELLA_TRANSCRIPTION_USD_PER_MINUTE to the provider's verified price before "
            "enabling transcription."
        )
    return "openai", settings.transcription_model_id


def get_transcriber(settings: Settings) -> Transcriber:
    if settings.transcription_provider == "mock":
        return MockTranscriber()
    assert settings.openai_api_key is not None
    return OpenAITranscriber(settings.openai_api_key.get_secret_value())


def serialize(job: TranscriptionJob) -> dict[str, Any]:
    return {
        "id": str(job.id),
        "artifact_id": str(job.artifact_id),
        "state": job.state,
        "provider": job.provider,
        "model": job.model_id,
        "is_mock": job.is_mock,
        "text": job.transcript_text,
        "segments": job.segments_json or [],
        "error": {"code": job.error_code, "message": job.error_safe_message}
        if job.error_code
        else None,
        "cost_usd": str(job.cost_usd) if job.cost_usd is not None else None,
        "created_at": job.created_at.isoformat(),
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


def latest_for_artifact(session: Session, artifact_id: uuid.UUID) -> TranscriptionJob | None:
    return session.scalar(
        select(TranscriptionJob)
        .where(TranscriptionJob.artifact_id == artifact_id)
        .order_by(TranscriptionJob.created_at.desc())
    )


def request(
    session: Session,
    settings: Settings,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    artifact_id: uuid.UUID,
    device_id: uuid.UUID,
    now: datetime,
) -> TranscriptionJob:
    budget.lock_owner(session, owner_id)
    art = art_svc.get_scoped(session, owner_id, scope, artifact_id)
    if art.kind != "audio":
        raise ValidationFailed("Only audio attachments can be transcribed.", code="not_audio")
    provider, model = configured(settings)
    existing = session.scalar(
        select(TranscriptionJob).where(
            TranscriptionJob.artifact_id == art.id,
            TranscriptionJob.provider == provider,
            TranscriptionJob.model_id == model,
            TranscriptionJob.state != "failed",
        )
    )
    if existing is not None:
        return existing  # never pay twice for the same audio
    minutes = Decimal(math.ceil((art.duration_ms or 0) / 60_000) or 1)
    price = (
        Decimal(0) if provider == "mock" else (settings.transcription_usd_per_minute or Decimal(0))
    )
    job = TranscriptionJob(
        id=uuid.uuid4(),
        owner_id=owner_id,
        artifact_id=art.id,
        provider=provider,
        model_id=model,
        state="queued",
        is_mock=provider == "mock",
        created_at=now,
    )
    session.add(job)
    session.flush()
    budget.reserve(
        session,
        settings,
        owner_id=owner_id,
        now=now,
        amount=price * minutes,
        kind="transcription",
        provider=provider,
        model_id=model,
        pricing_version="owner-configured" if provider != "mock" else "mock",
        transcription_job_id=job.id,
    )
    queue.enqueue(
        session,
        kind=TRANSCRIBE_JOB,
        payload={"job_id": str(job.id)},
        run_at=now,
        idempotency_key=f"transcribe:{job.id}",
        now=now,
        max_attempts=2,
    )
    audit.record(
        session,
        now=now,
        action="transcription.request",
        result_code="ok",
        owner_id=owner_id,
        actor_kind="device",
        actor_id=str(device_id),
        object_kind="artifact",
        object_id=art.id,
        metadata={"provider": provider},
    )
    return job


def run_transcription(
    ctx: JobContext, payload: dict[str, Any], transcriber: Transcriber | None = None
) -> None:
    try:
        jid = uuid.UUID(str(payload["job_id"]))
    except (KeyError, ValueError) as exc:
        raise TerminalError("malformed payload") from exc
    with transaction(ctx.factory) as s:
        job = s.get(TranscriptionJob, jid, with_for_update=True)
        if job is None or job.state in ("completed", "failed"):
            return
        if job.state == "processing":  # crashed mid-call: unknown outcome, do not resend audio
            job.state, job.finished_at = "failed", ctx.now()
            job.error_code, job.error_safe_message = (
                "worker_restarted",
                ("Transcription was interrupted. Tap Transcribe to try again."),
            )
            _settle(s, job, ctx.now(), billed_unknown=True)
            return
        from della.models import Artifact

        art = s.get(Artifact, job.artifact_id)
        if art is None or art.storage_key is None:
            job.state, job.error_code = "failed", "audio_missing"
            job.error_safe_message, job.finished_at = (
                "The audio file is no longer available.",
                ctx.now(),
            )
            _settle(s, job, ctx.now(), billed_unknown=False)
            return
        job.state = "processing"
        key, name, mime, model = (
            art.storage_key,
            art.filename or "voice.m4a",
            art.mime_type,
            job.model_id,
        )
    t = transcriber or get_transcriber(ctx.settings)
    try:
        result = t.transcribe(BlobStore(ctx.settings.blob_dir).read(key), name, mime, model)
        err: TranscriptionError | None = None
    except TranscriptionError as e:
        result, err = None, e
    with transaction(ctx.factory) as s:
        job = s.get(TranscriptionJob, jid, with_for_update=True)
        assert job is not None
        job.finished_at = ctx.now()
        if err is not None or result is None:
            assert err is not None
            job.state, job.error_code, job.error_safe_message = "failed", err.code, err.message
            _settle(
                s,
                job,
                ctx.now(),
                billed_unknown=err.code
                not in (
                    "provider_auth_failed",
                    "provider_rate_limited",
                    "provider_rejected_request",
                ),
            )
            return
        job.state, job.transcript_text, job.segments_json = (
            "completed",
            result.text,
            result.segments,
        )
        _settle(s, job, ctx.now(), billed_unknown=False, completed=True)


def _settle(
    s: Session,
    job: TranscriptionJob,
    now: datetime,
    *,
    billed_unknown: bool,
    completed: bool = False,
) -> None:
    ledger = s.scalar(
        select(AIUsageLedger).where(AIUsageLedger.transcription_job_id == job.id).with_for_update()
    )
    if ledger is None:
        return
    if completed or billed_unknown:
        budget.settle(ledger, now, actual=ledger.reserved_usd, source="estimate")
        job.cost_usd = ledger.reserved_usd
    else:
        budget.release(ledger, now)
        job.cost_usd = Decimal(0)
