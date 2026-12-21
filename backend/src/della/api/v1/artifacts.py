"""Attachment upload/download/delete and voice-note transcription."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from della.api.deps import Auth, Ctx, IdemKey, envelope, mutate
from della.api.schemas import TranscriptionIn
from della.db import transaction
from della.llm import transcription as tx
from della.media import artifacts as svc
from della.media.blobs import BlobStore

router = APIRouter(prefix="/v1", tags=["artifacts"])


def _max_upload(ctx: Any) -> int:
    s = ctx.settings
    largest: int = max(s.max_image_mb, s.max_audio_mb, s.max_pdf_mb, s.max_text_mb)
    return largest * 1024 * 1024


@router.post("/artifacts/uploads")
async def upload(
    request: Request,
    p: Auth,
    ctx: Ctx,
    filename: str | None = Query(None, max_length=255),
    security_domain: str = Query("personal", max_length=40),
    idempotency_key: IdemKey = None,
    content_length: Annotated[int | None, Header()] = None,
    x_content_sha256: Annotated[str | None, Header(max_length=64)] = None,
) -> Any:
    """Raw request body = file bytes. Size, type and integrity are checked server-side."""
    store = BlobStore(ctx.settings.blob_dir)
    staged = await svc.stage_stream(
        request.stream(), store, max_bytes=_max_upload(ctx), declared_length=content_length
    )

    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        art, created = svc.finalize_upload(
            s,
            ctx.settings,
            store,
            staged,
            owner_id=p.owner_id,
            device_id=p.device_id,
            scope=p.scope,
            domain=security_domain,
            filename=filename,
            expected_sha256=x_content_sha256,
            now=ctx.clock.now(),
        )
        out = svc.serialize(art, p.scope)
        out["deduplicated"] = not created
        return (201 if created else 200), out

    try:
        return mutate(
            ctx,
            p,
            scope="POST /v1/artifacts/uploads",
            key=idempotency_key,
            required=True,
            payload={"sha256": staged.sha256, "filename": filename, "domain": security_domain},
            fn=fn,
        )
    finally:
        staged.temp.unlink(missing_ok=True)  # replayed/failed requests leave nothing behind


@router.get("/artifacts/{artifact_id}")
def get_artifact(artifact_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        art = svc.get_scoped(s, p.owner_id, p.scope, artifact_id)
        job = tx.latest_for_artifact(s, art.id) if art.kind == "audio" else None
        return envelope(
            svc.serialize(art, p.scope, transcription=tx.serialize(job) if job else None)
        )


@router.get("/artifacts/{artifact_id}/content")
def artifact_content(artifact_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        art = svc.get_scoped(s, p.owner_id, p.scope, artifact_id)
        assert art.storage_key is not None
        path = BlobStore(ctx.settings.blob_dir).path_for(art.storage_key)
        name, mime = art.filename or "attachment", art.mime_type
    return FileResponse(
        path,
        media_type=mime,
        filename=name,
        content_disposition_type="attachment",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.delete("/artifacts/{artifact_id}")
def delete_artifact(artifact_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        svc.delete(
            s,
            BlobStore(ctx.settings.blob_dir),
            owner_id=p.owner_id,
            scope=p.scope,
            artifact_id=artifact_id,
            device_id=p.device_id,
            now=ctx.clock.now(),
        )
    return envelope({"deleted": True, "artifact_id": str(artifact_id)})


@router.post("/audio/transcriptions")
def request_transcription(
    body: TranscriptionIn, p: Auth, ctx: Ctx, idempotency_key: IdemKey = None
) -> Any:
    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        job = tx.request(
            s,
            ctx.settings,
            owner_id=p.owner_id,
            scope=p.scope,
            artifact_id=body.artifact_id,
            device_id=p.device_id,
            now=ctx.clock.now(),
        )
        return 202, tx.serialize(job)

    return mutate(
        ctx,
        p,
        scope="POST /v1/audio/transcriptions",
        key=idempotency_key,
        required=False,
        payload=body.model_dump(mode="json"),
        fn=fn,
    )


@router.get("/audio/transcriptions/{job_id}")
def get_transcription(job_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    from della.core.errors import NotFound
    from della.models import TranscriptionJob

    with transaction(ctx.factory) as s:
        job = s.get(TranscriptionJob, job_id)
        if job is None or job.owner_id != p.owner_id:
            raise NotFound("Transcription not found.")
        svc.get_scoped(s, p.owner_id, p.scope, job.artifact_id)  # domain check via the audio
        return envelope(tx.serialize(job))
