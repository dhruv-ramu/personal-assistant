"""Trace ID propagation across request -> job -> result."""

from __future__ import annotations

import re
import secrets
from contextvars import ContextVar

_trace_id: ContextVar[str | None] = ContextVar("della_trace_id", default=None)
_VALID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def new_trace_id() -> str:
    return secrets.token_hex(12)


def accept_or_new(candidate: str | None) -> str:
    if candidate and _VALID.match(candidate):
        return candidate
    return new_trace_id()


def get_trace_id() -> str:
    tid = _trace_id.get()
    if tid is None:
        tid = new_trace_id()
        _trace_id.set(tid)
    return tid


def set_trace_id(tid: str) -> None:
    _trace_id.set(tid)
