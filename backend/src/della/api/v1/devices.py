from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Header
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from della.api.deps import Auth, Ctx, envelope, mutate
from della.audit import log as audit
from della.auth.sessions import revoke_device_sessions
from della.core.errors import NotFound
from della.db import transaction
from della.domain.dates import zone
from della.models import Device, SecurityDomain, User
from della.reminders.service import ReminderConfig, bump_revision, replan_owner, schedule_lock

FOLLOW_KEY = "timezone_follows_device"


def follows_device(user: User) -> bool:
    return bool((user.preferences_json or {}).get(FOLLOW_KEY, True))


class TimezoneIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # The reporting device's current IANA zone (iOS/macOS set it from the owner's location).
    timezone: str = Field(min_length=1, max_length=64)
    follow_device: bool | None = None
    # Only used when not following the device: an explicit home zone chosen by the owner.
    home_timezone: str | None = Field(default=None, max_length=64)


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
                "timezone_follows_device": follows_device(user),
                "device_id": str(p.device_id),
                "domains": [
                    {"slug": slug, "label": labels.get(slug, slug)}
                    for slug in sorted(p.scope.by_slug)
                ],
            }
        )


@router.patch("/me/timezone")
def set_timezone(
    body: TimezoneIn,
    p: Auth,
    ctx: Ctx,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> Any:
    """A device reports its zone. With "follow device" on (the default), the home zone follows it:
    date-only deadlines, quiet hours and Della's brief then use local time wherever the owner is.
    Timed deadlines keep their own zones. Reminders are re-planned under the schedule lock."""
    zone(body.timezone)
    if body.home_timezone:
        zone(body.home_timezone)
    cfg = ReminderConfig.from_settings(ctx.settings)

    def fn(s: Session) -> tuple[int, dict[str, Any]]:
        now = ctx.clock.now()
        user = s.get(User, p.owner_id, with_for_update=True)
        assert user is not None
        prefs_json = dict(user.preferences_json or {})
        if body.follow_device is not None:
            prefs_json[FOLLOW_KEY] = body.follow_device
            user.preferences_json = prefs_json
        follow = bool(prefs_json.get(FOLLOW_KEY, True))
        old_home = user.home_timezone
        user.current_timezone = body.timezone
        new_home = body.timezone if follow else (body.home_timezone or old_home)
        replanned = 0
        if new_home != old_home:
            user.home_timezone = new_home
            prefs = schedule_lock(s, p.owner_id, now, cfg)
            replanned = replan_owner(
                s,
                p.owner_id,
                home_tz=new_home,
                now=now,
                cfg=cfg,
                reason="home_timezone_changed",
                prefs=prefs,
            )
            if replanned == 0:
                # Check-ins and quiet hours are local-time based: devices must re-sync either way.
                bump_revision(s, prefs, now, "home_timezone_changed")
        audit.record(
            s,
            now=now,
            action="profile.timezone",
            result_code="ok",
            owner_id=p.owner_id,
            actor_kind="device",
            actor_id=str(p.device_id),
            object_kind="user",
            object_id=p.owner_id,
            metadata={
                "home_changed": new_home != old_home,
                "follow_device": follow,
                "replanned_tasks": replanned,
            },
        )
        return 200, {
            "home_timezone": user.home_timezone,
            "current_timezone": user.current_timezone,
            "timezone_follows_device": follow,
            "replanned_tasks": replanned,
        }

    return mutate(
        ctx,
        p,
        scope="profile:timezone",
        key=idempotency_key,
        required=False,
        payload=body.model_dump(mode="json", exclude_unset=True),
        fn=fn,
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
