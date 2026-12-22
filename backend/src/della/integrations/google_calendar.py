"""Google Calendar, read-only (spec §10.1-10.2, ADR-0005).

OAuth: authorization code + PKCE (S256), one-time hashed `state` bound to owner/device/domain with a
10-minute life, exact redirect URI. Tokens encrypted at rest. `invalid_grant` -> auth_required
(stale data is labelled, never shown as current).
Sync: primary calendar, `singleEvents=true` (recurring instances keep `recurringEventId`), initial
window from 7 days ago, then `syncToken`. The token is stored only after *all* pages are written in
one transaction. 410 -> wipe this calendar's mirror and rebuild. 429/5xx -> retry with backoff.
Push channels need a public HTTPS webhook (Gate F); until then the scheduler polls."""

from __future__ import annotations

import base64
import hashlib
import secrets
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from della.audit import log as audit
from della.config import Settings
from della.core import crypto
from della.core.errors import AppError, NotFound, ValidationFailed
from della.domain.domains import DomainScope
from della.jobs import queue
from della.models import CalendarEvent, CalendarSyncState, ExternalAccount, OAuthState

PROVIDER = "google_calendar"
SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 (endpoint URL, not a secret)
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/{cal}/events"
SYNC_JOB = "calendar.sync"
STATE_TTL = timedelta(minutes=10)
MAX_PAGES = 50

# Tests replace this with an httpx.Client on a MockTransport. Never reached in tests otherwise.
HTTP_FACTORY: Callable[[], httpx.Client] = lambda: httpx.Client(timeout=20)  # noqa: E731


class NotConfigured(AppError):
    status_code = 503
    code = "integration_not_configured"


class AuthRequired(Exception):
    """Google rejected the grant (revoked/expired). The account needs reconnecting."""


class Transient(Exception):
    """429 / 5xx / network: retry later."""


def configured(settings: Settings) -> bool:
    return bool(
        settings.google_client_id and settings.google_client_secret and redirect_uri(settings)
    )


def redirect_uri(settings: Settings) -> str | None:
    return settings.google_redirect_uri or (
        f"{settings.public_base_url.rstrip('/')}/v1/integrations/{PROVIDER}/callback"
        if settings.public_base_url.startswith("https://")
        else None
    )


def _secret(settings: Settings) -> str:
    return settings.secret_key.get_secret_value()


def _hash(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


# --------------------------------------------------------------------------- OAuth


def authorize_url(
    session: Session,
    settings: Settings,
    *,
    owner_id: uuid.UUID,
    device_id: uuid.UUID,
    scope: DomainScope,
    domain: str,
    now: datetime,
) -> str:
    if not configured(settings):
        raise NotConfigured("Google Calendar isn't set up on the server yet (no OAuth client).")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    session.add(
        OAuthState(
            state_hash=_hash(state),
            owner_id=owner_id,
            device_id=device_id,
            provider=PROVIDER,
            domain_id=scope.require(domain),
            verifier_enc=crypto.encrypt(_secret(settings), verifier),
            created_at=now,
            expires_at=now + STATE_TTL,
        )
    )
    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": redirect_uri(settings),
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return f"{AUTH_URL}?{urlencode(params)}"


def complete(
    session: Session, settings: Settings, *, state: str, code: str, now: datetime
) -> ExternalAccount:
    row = session.scalar(
        select(OAuthState).where(OAuthState.state_hash == _hash(state)).with_for_update()
    )
    if row is None or row.used_at is not None or row.expires_at <= now or row.provider != PROVIDER:
        raise ValidationFailed(
            "This sign-in link expired or was already used.", code="oauth_state_invalid"
        )
    row.used_at = now
    verifier = crypto.decrypt(_secret(settings), row.verifier_enc)
    assert settings.google_client_secret is not None
    with HTTP_FACTORY() as http:
        r = http.post(
            TOKEN_URL,
            data={
                "code": code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret.get_secret_value(),
                "redirect_uri": redirect_uri(settings),
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            },
        )
    if r.status_code != 200:
        raise ValidationFailed(
            "Google didn't accept the sign-in. Try connecting again.", code="oauth_exchange_failed"
        )
    tok = r.json()
    granted = set(str(tok.get("scope", "")).split())
    if SCOPE not in granted:
        raise ValidationFailed("Calendar read access wasn't granted.", code="oauth_scope_missing")
    acct = session.scalar(
        select(ExternalAccount)
        .where(ExternalAccount.owner_id == row.owner_id, ExternalAccount.provider == PROVIDER)
        .with_for_update()
    )
    if acct is None:
        acct = ExternalAccount(
            id=uuid.uuid4(), owner_id=row.owner_id, provider=PROVIDER, created_at=now
        )
        session.add(acct)
    if tok.get("refresh_token"):
        acct.refresh_token_enc = crypto.encrypt(_secret(settings), tok["refresh_token"])
    acct.access_token_enc = crypto.encrypt(_secret(settings), tok["access_token"])
    acct.access_expires_at = now + timedelta(seconds=int(tok.get("expires_in", 3600)) - 60)
    acct.scopes_json = {"granted": sorted(granted)}
    acct.domain_id = row.domain_id
    acct.consent_state, acct.status, acct.error_code, acct.last_auth_at = (
        "granted",
        "connected",
        None,
        now,
    )
    session.flush()
    queue.enqueue(
        session,
        kind=SYNC_JOB,
        payload={"account_id": str(acct.id)},
        run_at=now,
        idempotency_key=f"{SYNC_JOB}:{acct.id}:connect:{now.timestamp():.0f}",
        now=now,
    )
    audit.record(
        session,
        now=now,
        action="integration.connect",
        result_code="ok",
        owner_id=row.owner_id,
        actor_kind="device",
        actor_id=str(row.device_id),
        object_kind="external_account",
        object_id=acct.id,
        metadata={"provider": PROVIDER},
    )
    return acct


def _access_token(
    session: Session, settings: Settings, acct: ExternalAccount, now: datetime, http: httpx.Client
) -> str:
    if acct.access_token_enc and acct.access_expires_at and acct.access_expires_at > now:
        tok = crypto.decrypt(_secret(settings), acct.access_token_enc)
        if tok:
            return tok
    refresh = crypto.decrypt(_secret(settings), acct.refresh_token_enc or "")
    if not refresh:
        raise AuthRequired("no usable refresh token")
    assert settings.google_client_secret is not None
    r = http.post(
        TOKEN_URL,
        data={
            "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret.get_secret_value(),
            "refresh_token": refresh,
            "grant_type": "refresh_token",
        },
    )
    if r.status_code == 400 and r.json().get("error") == "invalid_grant":
        raise AuthRequired("invalid_grant")
    if r.status_code != 200:
        raise Transient(f"token refresh {r.status_code}")
    body = r.json()
    acct.access_token_enc = crypto.encrypt(_secret(settings), body["access_token"])
    acct.access_expires_at = now + timedelta(seconds=int(body.get("expires_in", 3600)) - 60)
    return str(body["access_token"])


# --------------------------------------------------------------------------- sync


def _parse_dt(v: str | None) -> datetime | None:
    return datetime.fromisoformat(v.replace("Z", "+00:00")) if v else None


def _upsert(
    session: Session, acct: ExternalAccount, cal: str, ev: dict[str, Any], now: datetime
) -> None:
    if ev.get("status") == "cancelled":
        session.execute(
            delete(CalendarEvent).where(
                CalendarEvent.account_id == acct.id,
                CalendarEvent.calendar_id == cal,
                CalendarEvent.provider_event_id == ev["id"],
            )
        )
        return
    start, end = ev.get("start", {}), ev.get("end", {})
    values = {
        "id": uuid.uuid4(),
        "owner_id": acct.owner_id,
        "domain_id": acct.domain_id,
        "account_id": acct.id,
        "calendar_id": cal,
        "provider_event_id": ev["id"],
        "ical_uid": ev.get("iCalUID"),
        "recurring_event_id": ev.get("recurringEventId"),
        "status": ev.get("status", "confirmed"),
        "summary": ev.get("summary"),
        "location": ev.get("location"),
        "start_at": _parse_dt(start.get("dateTime")),
        "end_at": _parse_dt(end.get("dateTime")),
        "start_date": date.fromisoformat(start["date"]) if start.get("date") else None,
        "end_date": date.fromisoformat(end["date"]) if end.get("date") else None,
        "timezone": start.get("timeZone"),
        "provider_updated": _parse_dt(ev.get("updated")),
        "etag": ev.get("etag"),
        "synced_at": now,
    }
    upd = {
        k: v
        for k, v in values.items()
        if k not in ("id", "owner_id", "account_id", "calendar_id", "provider_event_id")
    }
    session.execute(
        insert(CalendarEvent)
        .values(**values)
        .on_conflict_do_update(
            index_elements=["account_id", "calendar_id", "provider_event_id"], set_=upd
        )
    )


def sync_account(
    session: Session, settings: Settings, account_id: uuid.UUID, now: datetime
) -> dict[str, Any]:
    """One sync pass for the primary calendar. Raises Transient for retryable failures."""
    acct = session.get(ExternalAccount, account_id, with_for_update=True)
    if acct is None or acct.provider != PROVIDER or acct.status in ("auth_required", "disabled"):
        return {"skipped": True}
    acct.last_attempt_at = now
    cal = "primary"
    state = session.get(CalendarSyncState, (acct.id, cal))
    if state is None:
        state = CalendarSyncState(account_id=acct.id, calendar_id=cal)
        session.add(state)
    with HTTP_FACTORY() as http:
        try:
            token = _access_token(session, settings, acct, now, http)
        except AuthRequired:
            acct.status, acct.error_code = "auth_required", "invalid_grant"
            return {"auth_required": True}
        rebuilt = False
        page_token: str | None = None
        changed = 0
        events_buffer: list[dict[str, Any]] = []
        next_sync: str | None = None
        for _ in range(MAX_PAGES):
            params: dict[str, Any] = {
                "singleEvents": "true",
                "maxResults": 250,
                "showDeleted": "true",
            }
            if state.sync_token:
                params["syncToken"] = state.sync_token
            else:
                params["timeMin"] = (now - timedelta(days=7)).isoformat().replace("+00:00", "Z")
            if page_token:
                params["pageToken"] = page_token
            r = http.get(
                EVENTS_URL.format(cal=cal),
                params=params,
                headers={"Authorization": f"Bearer {token}"},
            )
            if r.status_code == 410:
                # Sync token invalidated: drop this calendar's mirror and rebuild (tasks untouched).
                session.execute(
                    delete(CalendarEvent).where(
                        CalendarEvent.account_id == acct.id, CalendarEvent.calendar_id == cal
                    )
                )
                state.sync_token, page_token, events_buffer, rebuilt = None, None, [], True
                continue
            if r.status_code == 401:
                acct.access_expires_at = None
                raise Transient("access token rejected")
            if r.status_code in (429, 500, 502, 503, 504) or (
                r.status_code == 403 and "rateLimit" in r.text
            ):
                raise Transient(f"google {r.status_code}")
            if r.status_code != 200:
                acct.status, acct.error_code = "degraded", f"http_{r.status_code}"
                return {"error": r.status_code}
            body = r.json()
            events_buffer.extend(body.get("items", []))
            page_token = body.get("nextPageToken")
            if not page_token:
                next_sync = body.get("nextSyncToken")
                break
        else:
            raise Transient("too many pages")
    for ev in events_buffer:
        _upsert(session, acct, cal, ev, now)
        changed += 1
    # Cursor moves only after every page's changes are written (same transaction).
    state.sync_token = next_sync
    state.last_sync_at = now
    if rebuilt or state.last_full_sync_at is None:
        state.last_full_sync_at = now
    acct.status, acct.error_code, acct.last_successful_sync_at = "connected", None, now
    return {"changed": changed, "rebuilt": rebuilt}


def enqueue_due_syncs(session: Session, settings: Settings, now: datetime) -> int:
    window = int(now.timestamp() // (settings.calendar_sync_minutes * 60))
    n = 0
    for acct in session.scalars(
        select(ExternalAccount).where(
            ExternalAccount.provider == PROVIDER,
            ExternalAccount.status.in_(("connected", "degraded")),
        )
    ):
        job = queue.enqueue(
            session,
            kind=SYNC_JOB,
            payload={"account_id": str(acct.id)},
            run_at=now,
            idempotency_key=f"{SYNC_JOB}:{acct.id}:{window}",
            now=now,
        )
        n += job is not None
    return n


def disconnect(
    session: Session,
    settings: Settings,
    *,
    owner_id: uuid.UUID,
    device_id: uuid.UUID,
    now: datetime,
) -> None:
    acct = session.scalar(
        select(ExternalAccount)
        .where(ExternalAccount.owner_id == owner_id, ExternalAccount.provider == PROVIDER)
        .with_for_update()
    )
    if acct is None:
        raise NotFound("Google Calendar isn't connected.")
    tok = crypto.decrypt(_secret(settings), acct.refresh_token_enc or "")
    if tok:
        try:
            with HTTP_FACTORY() as http:
                http.post(REVOKE_URL, data={"token": tok})
        except httpx.HTTPError:
            pass  # local data is removed regardless; revocation is best effort
    session.execute(delete(CalendarEvent).where(CalendarEvent.account_id == acct.id))
    session.execute(delete(CalendarSyncState).where(CalendarSyncState.account_id == acct.id))
    acct.refresh_token_enc = acct.access_token_enc = None
    acct.status, acct.consent_state, acct.error_code = "disabled", "revoked", None
    audit.record(
        session,
        now=now,
        action="integration.disconnect",
        result_code="ok",
        owner_id=owner_id,
        actor_kind="device",
        actor_id=str(device_id),
        object_kind="external_account",
        object_id=acct.id,
        metadata={"provider": PROVIDER},
    )


def status(
    session: Session, settings: Settings, owner_id: uuid.UUID, now: datetime
) -> dict[str, Any]:
    acct = session.scalar(
        select(ExternalAccount).where(
            ExternalAccount.owner_id == owner_id, ExternalAccount.provider == PROVIDER
        )
    )
    if not configured(settings):
        st = "not_configured"
    elif acct is None or acct.status == "disabled":
        st = "not_connected"
    else:
        st = acct.status
        stale = acct.last_successful_sync_at is None or (
            now - acct.last_successful_sync_at
            > timedelta(minutes=settings.calendar_sync_minutes * 4)
        )
        if st == "connected" and stale:
            st = "degraded"
    return {
        "provider": PROVIDER,
        "status": st,
        "connected": st in ("connected", "degraded"),
        "last_successful_sync_at": acct.last_successful_sync_at.isoformat()
        if acct and acct.last_successful_sync_at
        else None,
        "error_code": acct.error_code if acct else None,
    }


def events_between(
    session: Session,
    owner_id: uuid.UUID,
    scope: DomainScope,
    start: datetime,
    end: datetime,
    day_start: date,
    day_end: date,
) -> list[CalendarEvent]:
    from sqlalchemy import and_, or_

    return list(
        session.scalars(
            select(CalendarEvent)
            .where(
                CalendarEvent.owner_id == owner_id,
                CalendarEvent.domain_id.in_(scope.ids),
                or_(
                    and_(CalendarEvent.start_at < end, CalendarEvent.end_at > start),
                    and_(CalendarEvent.start_date <= day_end, CalendarEvent.end_date > day_start),
                ),
            )
            .order_by(CalendarEvent.start_date, CalendarEvent.start_at)
        )
    )
