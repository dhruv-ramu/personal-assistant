"""Redaction for logs and audit metadata: secrets and private text never leave in clear."""

from __future__ import annotations

import re
from typing import Any

SENSITIVE_KEYS = re.compile(
    r"(token|secret|password|authorization|code|cookie|body|text|title|detail|content|key)",
    re.IGNORECASE,
)
SAFE_KEYS = frozenset(
    {"code_id", "error_code", "result_code", "status_code", "idempotency_key_hash"}
)
TOKEN_PATTERN = re.compile(r"\b(?:dat|drt)_[A-Za-z0-9_-]{20,}")
BEARER_PATTERN = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+")
REDACTED = "[redacted]"


def redact_text(value: str) -> str:
    value = BEARER_PATTERN.sub("Bearer " + REDACTED, value)
    return TOKEN_PATTERN.sub(REDACTED, value)


def redact(value: Any, key: str | None = None) -> Any:
    if key is not None and key not in SAFE_KEYS and SENSITIVE_KEYS.search(key):
        return REDACTED
    if isinstance(value, dict):
        return {k: redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return redact_text(value)
    return value
