"""Digital-PDF text extraction, page by page. No OCR: a PDF without a text layer is marked
`requires_ocr` and no text is invented."""

from __future__ import annotations

import io
import uuid
from typing import Any

from sqlalchemy import delete

from della.db import transaction
from della.jobs.handlers import JobContext, TerminalError
from della.media.blobs import BlobStore
from della.models import Artifact, ArtifactSegment

MAX_TOTAL_CHARS = 2_000_000
MIN_CHARS_PER_PAGE = 20


def extract_pages(data: bytes, max_pages: int) -> list[str]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data), strict=False)
    if reader.is_encrypted:
        raise ValueError("encrypted")
    out: list[str] = []
    total = 0
    for i, page in enumerate(reader.pages):
        if i >= max_pages:
            break
        try:
            text = page.extract_text() or ""
        except Exception:  # one bad page must not fail the document
            text = ""
        text = text.replace("\x00", "").strip()
        total += len(text)
        if total > MAX_TOTAL_CHARS:
            text = text[: max(0, len(text) - (total - MAX_TOTAL_CHARS))]
        out.append(text)
        if total >= MAX_TOTAL_CHARS:
            break
    return out


def extract_pdf(ctx: JobContext, payload: dict[str, Any]) -> None:
    try:
        aid = uuid.UUID(str(payload["artifact_id"]))
    except (KeyError, ValueError) as exc:
        raise TerminalError("malformed payload") from exc
    with transaction(ctx.factory) as s:
        art = s.get(Artifact, aid)
        if art is None or art.storage_key is None or art.deleted_at is not None:
            return
        key = art.storage_key
    store = BlobStore(ctx.settings.blob_dir)
    try:
        pages = extract_pages(store.read(key), ctx.settings.max_pdf_pages)
        error = None
    except Exception:
        pages, error = [], "The PDF text could not be extracted."
    with transaction(ctx.factory) as s:
        art = s.get(Artifact, aid, with_for_update=True)
        if art is None:
            return
        s.execute(delete(ArtifactSegment).where(ArtifactSegment.artifact_id == aid))
        if error:
            art.processing_state, art.extraction_error = "failed", error
            return
        offset = 0
        chars = 0
        for i, text in enumerate(pages):
            s.add(
                ArtifactSegment(
                    artifact_id=aid,
                    ordinal=i,
                    page_number=i + 1,
                    text=text,
                    start_offset=offset,
                    end_offset=offset + len(text),
                    created_at=ctx.now(),
                )
            )
            offset += len(text) + 1
            chars += len(text)
        readable = sum(1 for t in pages if len(t) >= MIN_CHARS_PER_PAGE)
        if not pages or readable == 0:
            art.processing_state = "requires_ocr"
            art.extraction_error = "No text layer found (scanned PDF). OCR is not available yet."
        else:
            art.processing_state, art.index_state = "ready", "text_extracted"
