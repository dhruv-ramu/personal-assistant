"""Integration status. Gate A connects nothing; this endpoint must never claim otherwise."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from della.api.deps import Auth, Ctx, envelope
from della.integrations.registry import integration_statuses

router = APIRouter(prefix="/v1", tags=["integrations"])


@router.get("/integrations")
def list_integrations(p: Auth, ctx: Ctx) -> Any:
    return envelope(integration_statuses(ctx.settings))


@router.get("/notifications/status")
def notification_status(p: Auth, ctx: Ctx) -> Any:
    return envelope(
        {
            "server_push": (
                "configured_unverified" if ctx.settings.apns_enabled else "not_configured"
            ),
            "delivery_sink": "mock_sink",
            "note": "Gate A records reminders in an internal mock sink. No device is notified.",
        }
    )
