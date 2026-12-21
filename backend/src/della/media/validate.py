"""Content sniffing and validation. The client's declared Content-Type is never trusted."""

from __future__ import annotations

import io
import re
import unicodedata
import wave
from dataclasses import dataclass
from pathlib import Path

from della.config import Settings
from della.core.errors import AppError

MAX_IMAGE_PIXELS = 40_000_000  # decompression-bomb guard


class UnsupportedMedia(AppError):
    status_code = 415
    code = "unsupported_media"


class MediaRejected(AppError):
    status_code = 422
    code = "media_rejected"


@dataclass(frozen=True)
class MediaInfo:
    kind: str  # image | audio | pdf | text
    mime: str
    width: int | None = None
    height: int | None = None
    duration_ms: int | None = None
    page_count: int | None = None


def sniff(head: bytes) -> tuple[str, str] | None:
    """(kind, mime) from magic bytes, or None."""
    if head.startswith(b"\xff\xd8\xff"):
        return "image", "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image", "image/webp"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio", "audio/wav"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"M4A ", b"M4B ", b"mp42", b"isom", b"mp41", b"iso2"):
            return "audio", "audio/mp4"
        if brand in (b"heic", b"heix", b"mif1", b"msf1"):
            return None  # HEIC: the app converts to JPEG before upload
    if head.startswith(b"%PDF-"):
        return "pdf", "application/pdf"
    if head.startswith(
        (b"MZ", b"\x7fELF", b"\xca\xfe\xba\xbe", b"\xcf\xfa\xed\xfe", b"PK\x03\x04", b"#!")
    ):
        return None  # executables, archives, scripts
    return "text", "text/plain"  # confirmed below by strict UTF-8 decoding


def limit_bytes(settings: Settings, kind: str) -> int:
    mb = {
        "image": settings.max_image_mb,
        "audio": settings.max_audio_mb,
        "pdf": settings.max_pdf_mb,
        "text": settings.max_text_mb,
    }[kind]
    return mb * 1024 * 1024


def validate_file(path: Path, settings: Settings) -> MediaInfo:
    with path.open("rb") as f:
        head = f.read(64)
    found = sniff(head)
    if found is None:
        raise UnsupportedMedia(
            "This file type isn't supported. Use JPEG, PNG, WebP, M4A, WAV, PDF or plain text."
        )
    kind, mime = found
    size = path.stat().st_size
    if size > limit_bytes(settings, kind):
        raise MediaRejected(
            f"This {kind} is larger than the {limit_bytes(settings, kind) >> 20} MB limit.",
            code="file_too_large",
        )
    if size == 0:
        raise MediaRejected("The file is empty.", code="empty_file")
    if kind == "image":
        return _image(path, mime)
    if kind == "audio":
        return _audio(path, mime, settings)
    if kind == "pdf":
        return _pdf(path, settings)
    return _text(path)


def _image(path: Path, mime: str) -> MediaInfo:
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        with Image.open(path) as im:
            im.verify()
        with Image.open(path) as im:
            w, h = im.size
            im.load()
    except Image.DecompressionBombError as exc:
        raise MediaRejected("Image dimensions are too large.", code="image_too_large") from exc
    except Exception as exc:
        raise MediaRejected("The image is corrupt or unreadable.", code="corrupt_media") from exc
    if w * h > MAX_IMAGE_PIXELS:
        raise MediaRejected("Image dimensions are too large.", code="image_too_large")
    return MediaInfo("image", mime, width=w, height=h)


def _audio(path: Path, mime: str, settings: Settings) -> MediaInfo:
    try:
        if mime == "audio/wav":
            with wave.open(str(path), "rb") as w:
                seconds = w.getnframes() / float(w.getframerate())
        else:
            from mutagen.mp4 import MP4

            info = MP4(str(path)).info  # type: ignore[no-untyped-call]
            seconds = float(getattr(info, "length", 0) or 0)
    except Exception as exc:
        raise MediaRejected(
            "The audio file is corrupt or unreadable.", code="corrupt_media"
        ) from exc
    if seconds <= 0:
        raise MediaRejected("The audio file has no duration.", code="corrupt_media")
    if seconds > settings.max_audio_seconds:
        raise MediaRejected(
            f"Voice notes are limited to {settings.max_audio_seconds // 60} minutes.",
            code="audio_too_long",
        )
    return MediaInfo("audio", mime, duration_ms=int(seconds * 1000))


def _pdf(path: Path, settings: Settings) -> MediaInfo:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(str(path), strict=False)
        if reader.is_encrypted:
            raise MediaRejected("Password-protected PDFs aren't supported.", code="pdf_encrypted")
        pages = len(reader.pages)
    except MediaRejected:
        raise
    except (PdfReadError, ValueError, KeyError, OSError, TypeError) as exc:
        raise MediaRejected("The PDF is corrupt or unreadable.", code="corrupt_media") from exc
    if pages == 0:
        raise MediaRejected("The PDF has no pages.", code="corrupt_media")
    if pages > settings.max_pdf_pages:
        raise MediaRejected(
            f"PDFs are limited to {settings.max_pdf_pages} pages.", code="pdf_too_many_pages"
        )
    return MediaInfo("pdf", "application/pdf", page_count=pages)


def _text(path: Path) -> MediaInfo:
    data = path.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UnsupportedMedia("This file type isn't supported.") from exc
    if "\x00" in text:
        raise UnsupportedMedia("This file type isn't supported.")
    return MediaInfo("text", "text/plain")


_UNSAFE = re.compile(r"[^\w.\- ()]+", re.UNICODE)


def safe_display_name(name: str | None, kind: str) -> str:
    """Display name only (never a path): strip directories, controls and traversal."""
    base = (name or "").replace("\\", "/").split("/")[-1]
    base = unicodedata.normalize("NFC", base).strip().lstrip(".")
    base = _UNSAFE.sub("_", base)[:120]
    return (
        base
        or {"image": "image", "audio": "voice-note", "pdf": "document.pdf", "text": "note.txt"}[
            kind
        ]
    )


def image_for_model(data: bytes, max_side: int = 1568) -> tuple[str, bytes]:
    """Orient and downscale a copy for the model; the stored original is untouched."""
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data)) as src:
        im = ImageOps.exif_transpose(src)
        im.thumbnail((max_side, max_side))
        out = io.BytesIO()
        if im.mode in ("RGBA", "LA", "P"):
            im.save(out, format="PNG", optimize=True)
            return "image/png", out.getvalue()
        im.convert("RGB").save(out, format="JPEG", quality=85)
        return "image/jpeg", out.getvalue()
