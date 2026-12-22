from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from della.api.deps import Auth, Ctx, envelope
from della.db import transaction
from della.domain import habits as svc

router = APIRouter(prefix="/v1/habits", tags=["habits"])


@router.get("")
def list_habits(p: Auth, ctx: Ctx) -> Any:
    """Habit series with the current occurrence, streak, best streak and done-today."""
    with transaction(ctx.factory) as s:
        return envelope(
            svc.list_habits(
                s, owner_id=p.owner_id, scope=p.scope, now=ctx.clock.now(), home_tz=p.home_timezone
            )
        )
