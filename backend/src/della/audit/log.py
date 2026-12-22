"""Append-only audit trail."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from della.audit.redaction import redact
from della.core.trace import get_trace_id
from della.models import AuditLog


def record(
    session: Session,
    *,
    now: datetime,
    action: str,
    result_code: str,
    owner_id: uuid.UUID | None,
    actor_kind: str,
    actor_id: str | None = None,
    object_kind: str | None = None,
    object_id: str | uuid.UUID | None = None,
    source: str = "api",
    permitted: bool = True,
    metadata: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditLog(
            owner_id=owner_id,
            actor_kind=actor_kind,
            actor_id=actor_id,
            action=action,
            object_kind=object_kind,
            object_id=str(object_id) if object_id is not None else None,
            source=source,
            trace_id=get_trace_id(),
            permitted=permitted,
            result_code=result_code,
            occurred_at=now,
            metadata_redacted=redact(metadata or {}),
        )
    )
