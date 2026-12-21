"""Artifact upload, lookup and deletion. All lookups are owner- and domain-scoped."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from della.audit import log as audit
from della.config import Settings
from della.core.errors import Conflict, NotFound, ValidationFailed
from della.domain.domains import DomainScope
from della.jobs import queue
from della.media.blobs import BlobStore
from della.media.validate import MediaInfo, MediaRejected, safe_display_name, validate_file
from della.models import Artifact, ArtifactSegment, MessageAttachment

PDF_EXTRACT_JOB = "artifact.extract_pdf"


@dataclass(frozen=True)
class StagedUpload:
    temp: Path
    sha256: str
    size: int


async def stage_stream(
    chunks: AsyncIterator[bytes], store: BlobStore, *, max_bytes: int, declared_length: int | None
) -> StagedUpload:
    """Stream to a private temp file, enforcing the cap on *actual* bytes (headers can lie)."""
    if declared_length is not None and declared_length > max_bytes:
        raise MediaRejected(
            "The upload is larger than the maximum allowed size.", code="file_too_large"
        )
    temp = store.new_temp_path()
    digest = hashlib.sha256()
    size = 0
    try:
        with temp.open("wb") as f:
            async for chunk in chunks:
                size += len(chunk)
                if size > max_bytes:
                    raise MediaRejected(
                        "The upload is larger than the maximum allowed size.", code="file_too_large"
                    )
                digest.update(chunk)
                f.write(chunk)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return StagedUpload(temp, digest.hexdigest(), size)


def serialize(
    a: Artifact, scope: DomainScope, *, transcription: dict[str, Any] | None = None
) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "kind": a.kind,
        "mime_type": a.mime_type,
        "filename": a.filename,
        "size_bytes": a.size_bytes,
        "sha256": a.sha256,
        "domain": scope.slug_for(a.domain_id),
        "processing_state": a.processing_state,
        "extraction_error": a.extraction_error,
        "width": a.width,
        "height": a.height,
        "duration_ms": a.duration_ms,
        "page_count": a.page_count,
        "captured_at": a.captured_at.isoformat(),
        "classification": a.classification,
        "transcription": transcription,
    }


def finalize_upload(
    session: Session,
    settings: Settings,
    store: BlobStore,
    staged: StagedUpload,
    *,
    owner_id: uuid.UUID,
    device_id: uuid.UUID,
    scope: DomainScope,
    domain: str,
    filename: str | None,
    expected_sha256: str | None,
    now: datetime,
) -> tuple[Artifact, bool]:
    """Validate, dedupe and commit -> (artifact, created). Removes the temp file on failure."""
    try:
        domain_id = scope.require(domain)
        if expected_sha256 and expected_sha256.lower() != staged.sha256:
            raise MediaRejected(
                "The upload was corrupted in transit (checksum mismatch).", code="checksum_mismatch"
            )
        existing = session.scalar(
            select(Artifact).where(
                Artifact.owner_id == owner_id,
                Artifact.domain_id == domain_id,
                Artifact.sha256 == staged.sha256,
                Artifact.deleted_at.is_(None),
            )
        )
        if existing is not None:
            staged.temp.unlink(missing_ok=True)
            return existing, False
        info: MediaInfo = validate_file(staged.temp, settings)
        used = int(
            session.scalar(
                select(func.coalesce(func.sum(Artifact.size_bytes), 0)).where(
                    Artifact.owner_id == owner_id, Artifact.deleted_at.is_(None)
                )
            )
            or 0
        )
        if used + staged.size > settings.storage_quota_mb * 1024 * 1024:
            raise MediaRejected(
                "Your Della storage quota is full. Delete old attachments first.",
                code="storage_quota_exceeded",
            )
        art = Artifact(
            id=uuid.uuid4(),
            owner_id=owner_id,
            domain_id=domain_id,
            sha256=staged.sha256,
            mime_type=info.mime,
            filename=safe_display_name(filename, info.kind),
            size_bytes=staged.size,
            captured_at=now,
            kind=info.kind,
            width=info.width,
            height=info.height,
            duration_ms=info.duration_ms,
            page_count=info.page_count,
            device_id=device_id,
            scanning_state="validated",
            index_state="pending",
            processing_state="processing" if info.kind == "pdf" else "ready",
        )
        art.storage_key = BlobStore.make_key(owner_id, staged.sha256, art.id)
        session.add(art)
        session.flush()
        if info.kind == "pdf":
            queue.enqueue(
                session,
                kind=PDF_EXTRACT_JOB,
                payload={"artifact_id": str(art.id)},
                run_at=now,
                idempotency_key=f"pdf-extract:{art.id}",
                now=now,
                max_attempts=2,
            )
        audit.record(
            session,
            now=now,
            action="artifact.upload",
            result_code="ok",
            owner_id=owner_id,
            actor_kind="device",
            actor_id=str(device_id),
            object_kind="artifact",
            object_id=art.id,
            metadata={"kind": info.kind, "size_bytes": staged.size},
        )
        # Bytes become visible only after the row is flushed; commit happens in the caller.
        store.commit(staged.temp, art.storage_key)
        return art, True
    except BaseException:
        staged.temp.unlink(missing_ok=True)
        raise


def get_scoped(
    session: Session, owner_id: uuid.UUID, scope: DomainScope, artifact_id: uuid.UUID
) -> Artifact:
    art = session.scalar(
        select(Artifact).where(
            Artifact.id == artifact_id,
            Artifact.owner_id == owner_id,
            Artifact.domain_id.in_(scope.ids),
            Artifact.deleted_at.is_(None),
        )
    )
    if art is None or art.storage_key is None:
        raise NotFound("Attachment not found.")
    return art


def delete(
    session: Session,
    store: BlobStore,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    artifact_id: uuid.UUID,
    device_id: uuid.UUID,
    now: datetime,
) -> None:
    art = get_scoped(session, owner_id, scope, artifact_id)
    in_use = session.scalar(
        select(func.count())
        .select_from(MessageAttachment)
        .where(MessageAttachment.artifact_id == art.id)
    )
    if in_use:
        raise Conflict(
            "This attachment belongs to a sent message and can't be deleted yet.",
            code="artifact_in_use",
        )
    key = art.storage_key
    art.deleted_at, art.processing_state, art.storage_key = now, "deleted", None
    audit.record(
        session,
        now=now,
        action="artifact.delete",
        result_code="ok",
        owner_id=owner_id,
        actor_kind="device",
        actor_id=str(device_id),
        object_kind="artifact",
        object_id=art.id,
    )
    session.flush()
    if key:
        store.delete(key)


def segments(session: Session, artifact_id: uuid.UUID) -> list[ArtifactSegment]:
    return list(
        session.scalars(
            select(ArtifactSegment)
            .where(ArtifactSegment.artifact_id == artifact_id)
            .order_by(ArtifactSegment.ordinal)
        )
    )


def require_ready(arts: list[Artifact]) -> None:
    for a in arts:
        if a.processing_state == "processing":
            raise ValidationFailed(
                f"“{a.filename}” is still being processed. Try again shortly.",
                code="attachment_processing",
            )
        if a.processing_state == "failed":
            raise ValidationFailed(
                f"“{a.filename}” could not be processed.", code="attachment_failed"
            )
