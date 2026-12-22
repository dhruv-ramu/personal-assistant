"""Request authentication: every owner-data route depends on `Principal`."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from della.core.errors import Unauthorized
from della.core.security import hash_token
from della.domain.domains import DomainScope, scope_for_device
from della.models import AuthSession, Device, User


@dataclass(frozen=True)
class Principal:
    owner_id: uuid.UUID
    device_id: uuid.UUID
    session_id: uuid.UUID
    family_id: uuid.UUID
    home_timezone: str
    scope: DomainScope


def parse_bearer(header: str | None) -> str:
    if not header:
        raise Unauthorized("Authentication required.", code="auth_required")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise Unauthorized("Authentication required.", code="auth_required")
    return token.strip()


def authenticate(session: Session, token: str, now: datetime) -> Principal:
    row = session.execute(
        select(AuthSession, Device, User)
        .join(Device, Device.id == AuthSession.device_id)
        .join(User, User.id == AuthSession.user_id)
        .where(AuthSession.access_token_hash == hash_token(token))
    ).one_or_none()
    if row is None:
        raise Unauthorized("Invalid access token.", code="token_invalid")
    sess, device, user = row
    if device.revoked_at is not None:
        raise Unauthorized("This device has been revoked.", code="device_revoked")
    if sess.revoked_at is not None or sess.rotated_at is not None:
        raise Unauthorized("Session revoked.", code="session_revoked")
    if sess.access_expires_at <= now:
        raise Unauthorized("Access token expired.", code="token_expired")
    device.last_seen_at = now
    return Principal(
        owner_id=user.id,
        device_id=device.id,
        session_id=sess.id,
        family_id=sess.family_id,
        home_timezone=user.home_timezone,
        scope=scope_for_device(session, user.id, device.id),
    )
