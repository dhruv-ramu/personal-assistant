"""Owner bootstrap and one-time device pairing.

Protocol (documented in docs/threat_model.md):
  1. Admin CLI (SSH-only on the server) creates a code: 8 chars, <=10 min, stored as HMAC.
  2. Client POST /v1/auth/pair/start -> challenge_id (5 min, <=5 attempts, rate-limited per client).
  3. Client POST /v1/auth/pair/complete {challenge_id, code} -> device + session tokens.
     The code is consumed atomically (row lock); a code is invalidated after 5 wrong guesses
     in total. Tokens are only ever returned over the transport in use; production requires HTTPS.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from della.audit import log as audit
from della.auth import ratelimit
from della.auth.device_keys import parse_public_key
from della.auth.sessions import IssuedTokens, issue_session
from della.config import Settings
from della.core.errors import AppError, NotFound, Unauthorized
from della.core.security import generate_pairing_code, hash_pairing_code
from della.domain.domains import grant_all_domains, seed_domains
from della.models import Device, PairingChallenge, PairingCode, User

CHALLENGE_TTL = timedelta(minutes=5)
CHALLENGE_MAX_ATTEMPTS = 5
CODE_MAX_FAILURES = 5
GLOBAL_FAILURE_LIMIT = 20  # per hour, across all clients


class OwnerExists(AppError):
    status_code = 409
    code = "owner_exists"


@dataclass(frozen=True)
class NewPairingCode:
    code: str
    code_id: uuid.UUID
    expires_at: datetime


def get_owner(session: Session) -> User | None:
    return session.scalar(select(User))


def bootstrap_owner(
    session: Session, settings: Settings, now: datetime, *, display_name: str, timezone: str
) -> User:
    if not settings.bootstrap_allowed:
        raise AppError(
            "Owner bootstrap is disabled (DELLA_BOOTSTRAP_ALLOWED=false).",
            code="bootstrap_disabled",
            status_code=403,
        )
    if get_owner(session) is not None:
        raise OwnerExists("An owner already exists. Use `della admin pairing-code` instead.")
    owner = User(
        display_name=display_name,
        home_timezone=timezone,
        current_timezone=timezone,
        created_at=now,
        preferences_json={},
    )
    session.add(owner)
    session.flush()
    seed_domains(session, owner.id)
    audit.record(
        session,
        now=now,
        action="owner.bootstrap",
        result_code="ok",
        owner_id=owner.id,
        actor_kind="admin_cli",
        source="cli",
    )
    return owner


def create_pairing_code(session: Session, settings: Settings, now: datetime) -> NewPairingCode:
    owner = get_owner(session)
    if owner is None:
        raise NotFound("No owner exists yet. Run `della admin bootstrap-owner` first.")
    # Only one live code at a time.
    session.execute(
        update(PairingCode)
        .where(
            PairingCode.consumed_at.is_(None),
            PairingCode.invalidated_at.is_(None),
        )
        .values(invalidated_at=now)
    )
    code = generate_pairing_code()
    rec = PairingCode(
        owner_id=owner.id,
        code_hash=hash_pairing_code(code, settings.secret_key.get_secret_value()),
        created_at=now,
        expires_at=now + timedelta(seconds=settings.pairing_code_ttl_seconds),
    )
    session.add(rec)
    session.flush()
    audit.record(
        session,
        now=now,
        action="pairing_code.create",
        result_code="ok",
        owner_id=owner.id,
        actor_kind="admin_cli",
        source="cli",
        object_kind="pairing_code",
        object_id=rec.id,
    )
    return NewPairingCode(code=code, code_id=rec.id, expires_at=rec.expires_at)


def start_pairing(
    session: Session,
    settings: Settings,
    now: datetime,
    *,
    platform: str,
    device_name: str,
    client_key: str,
) -> PairingChallenge:
    window = settings.pairing_failure_window_seconds
    ratelimit.check(session, f"pair_start:{client_key}", now, limit=10, window_seconds=window)
    ratelimit.hit(session, f"pair_start:{client_key}", now)
    ch = PairingChallenge(
        platform=platform,
        device_name=device_name,
        client_key=client_key,
        created_at=now,
        expires_at=now + CHALLENGE_TTL,
    )
    session.add(ch)
    session.flush()
    return ch


def _fail(
    session: Session, now: datetime, client_key: str, reason: str, owner_id: uuid.UUID | None
) -> Unauthorized:
    ratelimit.hit(session, f"pair_fail:{client_key}", now)
    ratelimit.hit(session, "pair_fail:global", now)
    audit.record(
        session,
        now=now,
        action="pairing.complete",
        result_code=reason,
        owner_id=owner_id,
        actor_kind="anonymous",
        permitted=False,
        metadata={"client_key_hash": client_key[:12]},
    )
    return Unauthorized(
        "Pairing failed. Check the code or generate a new one.", code="pairing_failed"
    )


def complete_pairing(
    session: Session,
    settings: Settings,
    now: datetime,
    *,
    challenge_id: uuid.UUID,
    code: str,
    client_key: str,
    public_key: str | None = None,
) -> IssuedTokens:
    """Caller must commit even when this raises Unauthorized, so failures are counted.
    Use `PairingOutcome` pattern in the API layer."""
    window = settings.pairing_failure_window_seconds
    ratelimit.check(
        session,
        f"pair_fail:{client_key}",
        now,
        limit=settings.pairing_max_failures_per_window,
        window_seconds=window,
    )
    ratelimit.check(
        session, "pair_fail:global", now, limit=GLOBAL_FAILURE_LIMIT, window_seconds=3600
    )

    owner = get_owner(session)
    owner_id = owner.id if owner else None
    ch = session.scalar(
        select(PairingChallenge).where(PairingChallenge.id == challenge_id).with_for_update()
    )
    if (
        ch is None
        or ch.completed_at is not None
        or ch.expires_at <= now
        or ch.client_key != client_key
    ):
        raise _fail(session, now, client_key, "challenge_invalid", owner_id)
    ch.attempts += 1
    if ch.attempts > CHALLENGE_MAX_ATTEMPTS:
        raise _fail(session, now, client_key, "challenge_exhausted", owner_id)

    digest = hash_pairing_code(code, settings.secret_key.get_secret_value())
    rec = session.scalar(
        select(PairingCode).where(PairingCode.code_hash == digest).with_for_update()
    )
    if rec is None:
        # Count the wrong guess against whichever code is currently live.
        live = session.scalar(
            select(PairingCode)
            .where(PairingCode.consumed_at.is_(None), PairingCode.invalidated_at.is_(None))
            .with_for_update()
        )
        if live is not None:
            live.failed_attempts += 1
            if live.failed_attempts >= CODE_MAX_FAILURES:
                live.invalidated_at = now
        raise _fail(session, now, client_key, "code_invalid", owner_id)
    if rec.consumed_at is not None:
        raise _fail(session, now, client_key, "code_reused", owner_id)
    if rec.invalidated_at is not None:
        raise _fail(session, now, client_key, "code_invalidated", owner_id)
    if rec.expires_at <= now:
        raise _fail(session, now, client_key, "code_expired", owner_id)

    key_b64, fingerprint = parse_public_key(public_key) if public_key else (None, None)
    rec.consumed_at = now
    ch.completed_at = now
    device = Device(
        user_id=rec.owner_id,
        platform=ch.platform,
        friendly_name=ch.device_name,
        created_at=now,
        last_seen_at=now,
        public_key=key_b64,
        public_key_fingerprint=fingerprint,
    )
    session.add(device)
    session.flush()
    grant_all_domains(session, rec.owner_id, device.id, now)
    tokens = issue_session(
        session, settings, now, user_id=rec.owner_id, device_id=device.id, family_id=uuid.uuid4()
    )
    audit.record(
        session,
        now=now,
        action="pairing.complete",
        result_code="ok",
        owner_id=rec.owner_id,
        actor_kind="device",
        actor_id=str(device.id),
        object_kind="device",
        object_id=device.id,
        metadata={"device_bound": key_b64 is not None},
    )
    return tokens
