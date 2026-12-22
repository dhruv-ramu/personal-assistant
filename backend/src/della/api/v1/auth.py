from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from della.api.deps import Auth, Ctx, client_key, envelope
from della.api.schemas import PairCompleteIn, PairStartIn, RefreshIn
from della.audit import log as audit
from della.auth import pairing
from della.auth.sessions import IssuedTokens, RefreshReuse, revoke_family, rotate_refresh
from della.core.errors import AppError, Unauthorized

router = APIRouter(prefix="/v1/auth", tags=["auth"])


def _tokens(t: IssuedTokens) -> dict[str, Any]:
    return {
        "access_token": t.access_token,
        "token_type": "Bearer",
        "access_expires_at": t.access_expires_at.isoformat(),
        "refresh_token": t.refresh_token,
        "refresh_expires_at": t.refresh_expires_at.isoformat(),
        "device_id": str(t.device_id),
    }


@router.post("/pair/start")
def pair_start(body: PairStartIn, request: Request, ctx: Ctx) -> Any:
    s = ctx.factory()
    try:
        ch = pairing.start_pairing(
            s,
            ctx.settings,
            ctx.clock.now(),
            platform=body.platform,
            device_name=body.device_name,
            client_key=client_key(request),
        )
        s.commit()
        return envelope({"challenge_id": str(ch.id), "expires_at": ch.expires_at.isoformat()})
    finally:
        s.close()


@router.post("/pair/complete")
def pair_complete(body: PairCompleteIn, request: Request, ctx: Ctx) -> Any:
    s = ctx.factory()
    try:
        tokens = pairing.complete_pairing(
            s,
            ctx.settings,
            ctx.clock.now(),
            challenge_id=body.challenge_id,
            code=body.code,
            client_key=client_key(request),
            public_key=body.public_key,
        )
        s.commit()
        return envelope(_tokens(tokens), 201)
    except AppError:
        s.commit()  # persist failure counters and audit rows, then report the failure
        raise
    except BaseException:
        s.rollback()
        raise
    finally:
        s.close()


@router.post("/refresh")
def refresh(body: RefreshIn, ctx: Ctx) -> Any:
    s = ctx.factory()
    try:
        tokens = rotate_refresh(
            s,
            ctx.settings,
            ctx.clock.now(),
            body.refresh_token,
            proof_ts=body.proof.ts if body.proof else None,
            proof_sig=body.proof.sig if body.proof else None,
        )
        s.commit()
        return envelope(_tokens(tokens))
    except RefreshReuse:
        s.commit()  # the family revocation must stick
        raise Unauthorized(
            "Refresh token reuse detected; all sessions for this device were signed out.",
            code="refresh_reuse",
        ) from None
    except BaseException:
        s.rollback()
        raise
    finally:
        s.close()


@router.post("/logout")
def logout(p: Auth, ctx: Ctx) -> Any:
    s = ctx.factory()
    try:
        now = ctx.clock.now()
        revoke_family(s, p.family_id, now, "logout")
        audit.record(
            s,
            now=now,
            action="session.logout",
            result_code="ok",
            owner_id=p.owner_id,
            actor_kind="device",
            actor_id=str(p.device_id),
        )
        s.commit()
    finally:
        s.close()
    return envelope({"signed_out": True})


__all__ = ["pairing", "router"]
