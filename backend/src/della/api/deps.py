"""Shared request plumbing: app context, authentication, envelopes, idempotent mutations."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Header, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session, sessionmaker

from della.auth.deps import Principal, authenticate, parse_bearer
from della.config import Settings
from della.core.clock import Clock
from della.core.errors import PreconditionRequired, ValidationFailed
from della.core.trace import get_trace_id
from della.db import transaction
from della.domain.idempotency import run_idempotent, validate_key
from della.domain.tasks import Actor


@dataclass
class AppContext:
    settings: Settings
    factory: sessionmaker[Session]
    clock: Clock


def get_ctx(request: Request) -> AppContext:
    ctx: AppContext = request.app.state.ctx
    return ctx


Ctx = Annotated[AppContext, Depends(get_ctx)]


def get_principal(ctx: Ctx, authorization: Annotated[str | None, Header()] = None) -> Principal:
    token = parse_bearer(authorization)
    with transaction(ctx.factory) as s:
        return authenticate(s, token, ctx.clock.now())


Auth = Annotated[Principal, Depends(get_principal)]


def actor_of(p: Principal) -> Actor:
    return Actor(
        kind="device", id=str(p.device_id), owner_id=p.owner_id, home_timezone=p.home_timezone
    )


def client_key(request: Request) -> str:
    host = request.client.host if request.client else "unknown"
    return hashlib.sha256(host.encode()).hexdigest()[:32]


def envelope(
    data: Any, status: int = 200, headers: dict[str, str] | None = None, **meta: Any
) -> JSONResponse:
    return JSONResponse(
        {"data": data, "meta": {"trace_id": get_trace_id(), **meta}},
        status_code=status,
        headers=headers,
    )


def parse_if_match(value: str | None) -> int:
    if value is None:
        raise PreconditionRequired(
            "If-Match header with the task version is required.", code="if_match_required"
        )
    raw = value.strip().removeprefix("W/").strip('"')
    if not raw.isdigit():
        raise ValidationFailed(
            "If-Match must be the numeric task version.", code="if_match_invalid"
        )
    return int(raw)


def mutate(
    ctx: AppContext,
    p: Principal,
    *,
    scope: str,
    key: str | None,
    required: bool,
    payload: Any,
    fn: Callable[[Session], tuple[int, dict[str, Any]]],
) -> JSONResponse:
    """Run a mutation in one transaction; with an Idempotency-Key, replay/conflict semantics."""
    if key is None and required:
        validate_key(None)
    if key is None:
        with transaction(ctx.factory) as s:
            status, body = fn(s)
        return envelope(body, status)
    stored = run_idempotent(
        ctx.factory,
        owner_id=p.owner_id,
        scope=f"{p.device_id}:{scope}",
        key=validate_key(key),
        payload=payload,
        now=ctx.clock.now(),
        mutate=fn,
    )
    return envelope(
        stored.body,
        stored.status,
        headers={"Idempotent-Replayed": "true" if stored.replayed else "false"},
    )


IdemKey = Annotated[str | None, Header(alias="Idempotency-Key")]
IfMatch = Annotated[str | None, Header(alias="If-Match")]
