from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter
from sqlalchemy import select

from della.api.deps import Auth, Ctx, envelope
from della.audit import log as audit
from della.auth.sessions import revoke_device_sessions
from della.core.errors import NotFound
from della.db import transaction
from della.models import Device, SecurityDomain, User

router = APIRouter(prefix="/v1", tags=["devices"])


@router.get("/me")
def me(p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        user = s.get(User, p.owner_id)
        assert user is not None
        labels = {
            d.slug: d.label
            for d in s.scalars(select(SecurityDomain).where(SecurityDomain.owner_id == p.owner_id))
        }
        return envelope(
            {
                "display_name": user.display_name,
                "home_timezone": user.home_timezone,
                "current_timezone": user.current_timezone,
                "device_id": str(p.device_id),
                "domains": [
                    {"slug": slug, "label": labels.get(slug, slug)}
                    for slug in sorted(p.scope.by_slug)
                ],
            }
        )


@router.get("/devices")
def list_devices(p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        rows = s.scalars(
            select(Device).where(Device.user_id == p.owner_id).order_by(Device.created_at)
        )
        return envelope(
            [
                {
                    "id": str(d.id),
                    "platform": d.platform,
                    "name": d.friendly_name,
                    "created_at": d.created_at.isoformat(),
                    "last_seen_at": d.last_seen_at.isoformat() if d.last_seen_at else None,
                    "revoked_at": d.revoked_at.isoformat() if d.revoked_at else None,
                    "is_current": d.id == p.device_id,
                }
                for d in rows
            ]
        )


@router.delete("/devices/{device_id}")
def revoke_device(device_id: uuid.UUID, p: Auth, ctx: Ctx) -> Any:
    with transaction(ctx.factory) as s:
        now = ctx.clock.now()
        d = s.scalar(
            select(Device)
            .where(Device.id == device_id, Device.user_id == p.owner_id)
            .with_for_update()
        )
        if d is None:
            raise NotFound("Device not found.")
        if d.revoked_at is None:
            d.revoked_at = now
        revoke_device_sessions(s, d.id, now, "device_revoked")
        audit.record(
            s,
            now=now,
            action="device.revoke",
            result_code="ok",
            owner_id=p.owner_id,
            actor_kind="device",
            actor_id=str(p.device_id),
            object_kind="device",
            object_id=d.id,
        )
    return envelope({"revoked": True, "device_id": str(device_id)})
