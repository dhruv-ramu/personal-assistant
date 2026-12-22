"""Integration status. Nothing is connected yet; this endpoint must never claim otherwise.
Notification status moved to api.v1.reminders (Gate B2)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from fastapi.responses import RedirectResponse

from della.api.deps import Auth, Ctx, envelope
from della.core.errors import AppError, NotFound
from della.db import transaction
from della.integrations import google_calendar as gc
from della.integrations.registry import integration_statuses

router = APIRouter(prefix="/v1", tags=["integrations"])


@router.get("/integrations")
def list_integrations(p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        live = {gc.PROVIDER: gc.status(s, ctx.settings, p.owner_id, ctx.clock.now())}
    return envelope(integration_statuses(ctx.settings, live))


@router.get("/integrations/google_calendar/authorize")
def google_authorize(p: Auth, ctx: Ctx, domain: str = "personal") -> Any:
    with transaction(ctx.factory) as s:
        url = gc.authorize_url(
            s,
            ctx.settings,
            owner_id=p.owner_id,
            device_id=p.device_id,
            scope=p.scope,
            domain=domain,
            now=ctx.clock.now(),
        )
    return envelope(
        {"url": url, "scope": gc.SCOPE, "return_url": ctx.settings.google_app_return_url}
    )


@router.get("/integrations/google_calendar/callback", include_in_schema=False)
def google_callback(ctx: Ctx, state: str = "", code: str = "", error: str = "") -> Any:
    """Browser lands here from Google (unauthenticated; authorized by the one-time state)."""
    ret = ctx.settings.google_app_return_url
    if error or not state or not code:
        return RedirectResponse(f"{ret}?provider=google_calendar&result=cancelled", status_code=303)
    try:
        with transaction(ctx.factory) as s:
            gc.complete(s, ctx.settings, state=state, code=code, now=ctx.clock.now())
    except AppError as e:
        return RedirectResponse(
            f"{ret}?provider=google_calendar&result=error&code={e.code}", status_code=303
        )
    return RedirectResponse(f"{ret}?provider=google_calendar&result=connected", status_code=303)


@router.post("/integrations/google_calendar/sync")
def google_sync_now(p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        st = gc.status(s, ctx.settings, p.owner_id, ctx.clock.now())
        if not st["connected"]:
            raise NotFound("Google Calendar isn't connected.")
        n = gc.enqueue_due_syncs(s, ctx.settings, ctx.clock.now())
    return envelope({"queued": n})


@router.delete("/integrations/google_calendar")
def google_disconnect(p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        gc.disconnect(
            s, ctx.settings, owner_id=p.owner_id, device_id=p.device_id, now=ctx.clock.now()
        )
    return envelope({"disconnected": True, "cache_deleted": True})
