"""Integration status. Nothing is connected yet; this endpoint must never claim otherwise.
Notification status moved to api.v1.reminders (Gate B2)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from della.api.deps import Auth, Ctx, envelope
from della.integrations.registry import integration_statuses

router = APIRouter(prefix="/v1", tags=["integrations"])


@router.get("/integrations")
def list_integrations(p: Auth, ctx: Ctx) -> Any:
    return envelope(integration_statuses(ctx.settings))
