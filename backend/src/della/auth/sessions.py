"""Opaque access/refresh tokens with rotation and reuse detection.

Access tokens are opaque (not JWT) and looked up by hash, so revocation is immediate.
Refresh tokens rotate on every use; presenting an already-rotated refresh token revokes the
whole family (all sessions descended from one pairing)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from della.audit import log as audit
from della.config import Settings
from della.core.errors import Unauthorized
from della.core.security import generate_token, hash_token
from della.models import AuthSession, Device

ACCESS_PREFIX = "dat"
REFRESH_PREFIX = "drt"


@dataclass(frozen=True)
class IssuedTokens:
    access_token: str
    access_expires_at: datetime
    refresh_token: str
    refresh_expires_at: datetime
    device_id: uuid.UUID
    session_id: uuid.UUID


def issue_session(
    session: Session,
    settings: Settings,
    now: datetime,
    *,
    user_id: uuid.UUID,
    device_id: uuid.UUID,
    family_id: uuid.UUID,
    refresh_expires_at: datetime | None = None,
) -> IssuedTokens:
    access = generate_token(ACCESS_PREFIX)
    refresh = generate_token(REFRESH_PREFIX)
    row = AuthSession(
        user_id=user_id,
        device_id=device_id,
        family_id=family_id,
        refresh_token_hash=hash_token(refresh),
        access_token_hash=hash_token(access),
        access_expires_at=now + timedelta(seconds=settings.access_token_ttl_seconds),
        expires_at=refresh_expires_at
        or now + timedelta(seconds=settings.refresh_token_ttl_seconds),
        created_at=now,
    )
    session.add(row)
    session.flush()
    return IssuedTokens(access, row.access_expires_at, refresh, row.expires_at, device_id, row.id)


def revoke_family(session: Session, family_id: uuid.UUID, now: datetime, reason: str) -> None:
    session.execute(
        update(AuthSession)
        .where(
            AuthSession.family_id == family_id,
            AuthSession.revoked_at.is_(None),
        )
        .values(revoked_at=now, revoke_reason=reason)
    )


def revoke_device_sessions(
    session: Session, device_id: uuid.UUID, now: datetime, reason: str
) -> None:
    session.execute(
        update(AuthSession)
        .where(
            AuthSession.device_id == device_id,
            AuthSession.revoked_at.is_(None),
        )
        .values(revoked_at=now, revoke_reason=reason)
    )


class RefreshReuse(Exception):
    """Raised after the family has been revoked; the caller must COMMIT, then return 401."""


def rotate_refresh(
    session: Session, settings: Settings, now: datetime, refresh_token: str
) -> IssuedTokens:
    row = session.scalar(
        select(AuthSession)
        .where(AuthSession.refresh_token_hash == hash_token(refresh_token))
        .with_for_update()
    )
    if row is None:
        raise Unauthorized("Invalid refresh token.", code="refresh_invalid")
    device = session.get(Device, row.device_id)
    if device is None or device.revoked_at is not None:
        raise Unauthorized("This device has been revoked.", code="device_revoked")
    if row.rotated_at is not None:
        revoke_family(session, row.family_id, now, "refresh_reuse")
        audit.record(
            session,
            now=now,
            action="session.refresh",
            result_code="reuse_detected",
            owner_id=row.user_id,
            actor_kind="device",
            actor_id=str(row.device_id),
            permitted=False,
            object_kind="session_family",
            object_id=row.family_id,
        )
        raise RefreshReuse
    if row.revoked_at is not None or row.expires_at <= now:
        raise Unauthorized("Session expired or revoked.", code="session_revoked")
    tokens = issue_session(
        session,
        settings,
        now,
        user_id=row.user_id,
        device_id=row.device_id,
        family_id=row.family_id,
        refresh_expires_at=row.expires_at,
    )
    row.rotated_at = now
    row.replaced_by_id = tokens.session_id
    # The previous access token dies with the rotation.
    row.access_expires_at = now
    device.last_seen_at = now
    audit.record(
        session,
        now=now,
        action="session.refresh",
        result_code="ok",
        owner_id=row.user_id,
        actor_kind="device",
        actor_id=str(row.device_id),
    )
    return tokens
