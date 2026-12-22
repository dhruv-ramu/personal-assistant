from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import Field

from della.api.deps import Auth, Ctx, envelope
from della.api.schemas import _In
from della.audit import log as audit
from della.db import transaction
from della.domain import suggestions as svc

router = APIRouter(prefix="/v1/suggestions", tags=["suggestions"])


class DismissIn(_In):
    days: int | None = Field(default=None, ge=1, le=365)


@router.get("")
def list_(p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        return envelope(
            svc.build(
                s, owner_id=p.owner_id, scope=p.scope, now=ctx.clock.now(), home_tz=p.home_timezone
            )
        )


@router.post("/{key}/dismiss")
def dismiss(key: str, p: Auth, ctx: Ctx, body: DismissIn | None = None) -> Any:
    with transaction(ctx.factory) as s:
        now = ctx.clock.now()
        until = svc.dismiss(
            s, owner_id=p.owner_id, key=key, now=now, days=body.days if body else None
        )
        audit.record(
            s,
            now=now,
            action="suggestion.dismiss",
            result_code="ok",
            owner_id=p.owner_id,
            actor_kind="device",
            actor_id=str(p.device_id),
            object_kind="suggestion",
            object_id=key[:64],
        )
    return envelope({"key": key, "hidden_until": until.isoformat()})
