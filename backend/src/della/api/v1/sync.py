from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from della.api.deps import Auth, Ctx, envelope
from della.db import transaction
from della.domain import sync as svc

router = APIRouter(prefix="/v1/sync", tags=["sync"])


@router.get("/changes")
def changes(
    p: Auth, ctx: Ctx, after: str | None = None, limit: int = Query(200, ge=1, le=500)
) -> Any:
    with transaction(ctx.factory) as s:
        out = svc.changes(
            s,
            secret=ctx.settings.secret_key.get_secret_value(),
            owner_id=p.owner_id,
            device_id=p.device_id,
            scope=p.scope,
            now=ctx.clock.now(),
            home_tz=p.home_timezone,
            cursor=after,
            limit=limit,
        )
    return envelope(out)
