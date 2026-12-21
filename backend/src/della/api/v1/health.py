from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from sqlalchemy import text

from della.api.deps import Ctx
from della.auth.deps import authenticate, parse_bearer
from della.core.security import constant_time_equals
from della.db import transaction
from della.jobs import heartbeat, queue
from della.migrations_info import head_revision
from della.reminders.schedule import reminder_service_status

router = APIRouter(tags=["health"])


@router.get("/health/live")
def live() -> Any:
    return {
        "status": "ok",
        "checks": {"process": "ok"},
        "note": "process liveness only; see /health/worker for scheduler and worker",
    }


@router.get("/health/ready")
def ready(ctx: Ctx) -> Any:
    checks: dict[str, str] = {}
    try:
        with transaction(ctx.factory) as s:
            s.execute(text("SELECT 1"))
            checks["database"] = "ok"
            current = s.execute(text("SELECT version_num FROM alembic_version")).scalar()
            checks["migrations"] = "ok" if current == head_revision() else "pending"
    except Exception:
        checks.setdefault("database", "unavailable")
        checks.setdefault("migrations", "unknown")
    ok = all(v == "ok" for v in checks.values())
    return JSONResponse(
        {"status": "ok" if ok else "unavailable", "checks": checks}, status_code=200 if ok else 503
    )


@router.get("/health/worker")
def worker(
    ctx: Ctx,
    x_monitor_token: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> Any:
    configured = ctx.settings.monitor_token
    allowed = bool(
        configured
        and x_monitor_token
        and constant_time_equals(x_monitor_token, configured.get_secret_value())
    )
    if not allowed:
        with transaction(ctx.factory) as s:
            authenticate(s, parse_bearer(authorization), ctx.clock.now())  # raises 401
    now = ctx.clock.now()
    with transaction(ctx.factory) as s:
        beats = heartbeat.status(s, now, ctx.settings.heartbeat_stale_seconds)
        counts = queue.counts(s)
        late = queue.overdue_ready(s, now)
        reminders = reminder_service_status(s, now, ctx.settings)
    healthy = all(b["status"] == "ok" for b in beats.values()) and late == 0
    healthy = healthy and reminders["status"] == "ready"
    body = {
        "status": "ok" if healthy else "degraded",
        "components": beats,
        "jobs": counts,
        "jobs_late_over_60s": late,
        # Reminder-relevant view: scheduler and worker are judged separately; an HTTP 200 from
        # /health/live never implies reminders are being processed.
        "reminders": {
            **{k: v for k, v in reminders.items() if k != "jobs"},
            "remote_push": "not_configured" if not ctx.settings.apns_enabled else "not_implemented",
        },
    }
    return JSONResponse(body, status_code=200 if healthy else 503)
