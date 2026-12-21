"""Idempotent mutations: same key + same body -> original result; same key + different body -> 409.

The record is written in the same transaction as the mutation, so a crash leaves neither.
Concurrent duplicates race on the unique constraint; the loser rolls back and replays."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from della.core.errors import Conflict, ValidationFailed
from della.models import IdempotencyRecord

MAX_KEY_LEN = 200


@dataclass(frozen=True)
class StoredResponse:
    status: int
    body: dict[str, Any]
    replayed: bool


def request_hash(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def validate_key(key: str | None) -> str:
    if key is None or not key.strip():
        raise ValidationFailed(
            "Idempotency-Key header is required for this request.", code="idempotency_key_required"
        )
    key = key.strip()
    if len(key) > MAX_KEY_LEN or not key.isprintable():
        raise ValidationFailed("Idempotency-Key is invalid.", code="idempotency_key_invalid")
    return key


def _lookup(
    session: Session, owner_id: uuid.UUID, scope: str, key: str, req_hash: str
) -> StoredResponse | None:
    rec = session.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.owner_id == owner_id,
            IdempotencyRecord.scope == scope,
            IdempotencyRecord.key == key,
        )
    )
    if rec is None:
        return None
    if rec.request_hash != req_hash:
        raise Conflict(
            "This Idempotency-Key was already used with a different request.",
            code="idempotency_key_reused",
        )
    return StoredResponse(rec.response_status, rec.response_json, replayed=True)


def run_idempotent(
    factory: sessionmaker[Session],
    *,
    owner_id: uuid.UUID,
    scope: str,
    key: str,
    payload: Any,
    now: datetime,
    mutate: Callable[[Session], tuple[int, dict[str, Any]]],
) -> StoredResponse:
    req_hash = request_hash(payload)
    for _attempt in range(2):
        session = factory()
        try:
            existing = _lookup(session, owner_id, scope, key, req_hash)
            if existing is not None:
                session.rollback()
                return existing
            status, body = mutate(session)
            session.add(
                IdempotencyRecord(
                    owner_id=owner_id,
                    scope=scope,
                    key=key,
                    request_hash=req_hash,
                    response_status=status,
                    response_json=body,
                    created_at=now,
                )
            )
            session.commit()
            return StoredResponse(status, body, replayed=False)
        except IntegrityError as exc:
            session.rollback()
            if "idempotency_records" not in str(exc.orig):
                raise
            # A concurrent request with the same key won; loop to replay its result.
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()
    raise Conflict(
        "Concurrent request with the same Idempotency-Key is in progress.",
        code="idempotency_in_progress",
        retryable=True,
    )
