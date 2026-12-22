"""Gate D: Google Calendar read-only connector against a fake Google (httpx.MockTransport)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text

from della.integrations import google_calendar as gc
from della.jobs.handlers import JobContext, RetryableError, calendar_sync
from della.models import CalendarEvent, CalendarSyncState, ExternalAccount, Job


class FakeGoogle:
    def __init__(self) -> None:
        self.pages: list[dict[str, Any]] = []
        self.calls: list[httpx.Request] = []
        self.token_error: str | None = None
        self.next_status: int | None = None
        self.refreshes = 0

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        if req.url.path == "/token":
            body = parse_qs(req.content.decode())
            if body["grant_type"][0] == "refresh_token":
                self.refreshes += 1
                if self.token_error:
                    return httpx.Response(400, json={"error": self.token_error})
                return httpx.Response(
                    200, json={"access_token": "ya29.refreshed", "expires_in": 3600}
                )
            assert body["code_verifier"][0] and body["code"][0] == "good-code"
            return httpx.Response(
                200,
                json={
                    "access_token": "ya29.first",
                    "expires_in": 3600,
                    "refresh_token": "1//refresh-secret",
                    "scope": gc.SCOPE,
                },
            )
        if req.url.path == "/revoke":
            return httpx.Response(200)
        if "/calendars/primary/events" in req.url.path:
            if self.next_status:
                st, self.next_status = self.next_status, None
                return httpx.Response(st, json={"error": {"code": st}})
            return httpx.Response(200, json=self.pages.pop(0))
        return httpx.Response(404)


@pytest.fixture
def google(monkeypatch, settings, app):  # type: ignore[no-untyped-def]
    fake = FakeGoogle()
    monkeypatch.setattr(
        gc, "HTTP_FACTORY", lambda: httpx.Client(transport=httpx.MockTransport(fake.handler))
    )
    cfg = settings.model_copy(
        update={
            "google_client_id": "cid.apps.googleusercontent.com",
            "google_client_secret": SecretStr("gsecret"),
            "google_redirect_uri": "https://della.test/v1/integrations/google_calendar/callback",
        }
    )
    app.state.ctx.settings = cfg
    fake.settings = cfg  # type: ignore[attr-defined]
    return fake


def ev(i: str, **kw: Any) -> dict[str, Any]:
    base = {
        "id": i,
        "status": "confirmed",
        "summary": f"Event {i}",
        "etag": f'"{i}"',
        "updated": "2027-01-05T10:00:00Z",
        "start": {"dateTime": "2027-01-05T10:00:00-08:00", "timeZone": "America/Los_Angeles"},
        "end": {"dateTime": "2027-01-05T11:00:00-08:00", "timeZone": "America/Los_Angeles"},
    }
    return {**base, **kw}


def connect(client, device, google) -> str:  # type: ignore[no-untyped-def]
    r = client.get("/v1/integrations/google_calendar/authorize", headers=device.headers)
    assert r.status_code == 200, r.text
    q = parse_qs(urlparse(r.json()["data"]["url"]).query)
    assert q["scope"] == [gc.SCOPE] and q["code_challenge_method"] == ["S256"]
    assert q["redirect_uri"] == ["https://della.test/v1/integrations/google_calendar/callback"]
    state = q["state"][0]
    cb = client.get(
        "/v1/integrations/google_calendar/callback",
        params={"state": state, "code": "good-code"},
        follow_redirects=False,
    )
    assert cb.status_code == 303 and cb.headers["location"].endswith("result=connected")
    return state


def run_sync(factory, settings, clock, account_id: uuid.UUID) -> None:  # type: ignore[no-untyped-def]
    calendar_sync(JobContext(factory, settings, clock.now), {"account_id": str(account_id)})


def test_not_configured_until_owner_adds_oauth_client(client, device) -> None:
    r = client.get("/v1/integrations/google_calendar/authorize", headers=device.headers)
    assert r.status_code == 503 and r.json()["error"]["code"] == "integration_not_configured"
    cal = next(
        i
        for i in client.get("/v1/integrations", headers=device.headers).json()["data"]
        if i["provider"] == "google_calendar"
    )
    assert cal["status"] == "not_configured" and cal["connected"] is False


def test_connect_encrypts_tokens_and_state_is_one_time(client, device, google, factory) -> None:
    state = connect(client, device, google)
    with factory() as s:
        acct = s.scalar(select(ExternalAccount))
        assert acct.status == "connected" and acct.refresh_token_enc
        raw = s.execute(
            text("SELECT refresh_token_enc, access_token_enc FROM external_accounts")
        ).one()
        assert "refresh-secret" not in raw[0] and "ya29" not in raw[1]  # encrypted at rest
        assert (
            s.scalar(select(func.count()).select_from(Job).where(Job.kind == "calendar.sync")) == 1
        )
    replay = client.get(
        "/v1/integrations/google_calendar/callback",
        params={"state": state, "code": "good-code"},
        follow_redirects=False,
    )
    assert (
        "result=error" in replay.headers["location"]
        and "oauth_state_invalid" in replay.headers["location"]
    )
    forged = client.get(
        "/v1/integrations/google_calendar/callback",
        params={"state": "not-a-state", "code": "x"},
        follow_redirects=False,
    )
    assert "oauth_state_invalid" in forged.headers["location"]


def test_initial_paged_sync_then_incremental_with_cancel_and_all_day(
    client, device, google, factory, clock
) -> None:
    connect(client, device, google)
    with factory() as s:
        acct_id = s.scalar(select(ExternalAccount.id))
    google.pages = [
        {"items": [ev("a"), ev("b", recurringEventId="series1")], "nextPageToken": "p2"},
        {
            "items": [ev("c", start={"date": "2027-01-05"}, end={"date": "2027-01-06"})],
            "nextSyncToken": "sync-1",
        },
    ]
    run_sync(factory, google.settings, clock, acct_id)
    with factory() as s:
        st = s.get(CalendarSyncState, (acct_id, "primary"))
        assert st.sync_token == "sync-1"
        rows = {e.provider_event_id: e for e in s.scalars(select(CalendarEvent))}
        assert set(rows) == {"a", "b", "c"}
        assert rows["b"].recurring_event_id == "series1"
        assert (
            rows["c"].start_at is None and str(rows["c"].start_date) == "2027-01-05"
        )  # all-day stays a date
    google.pages = [
        {
            "items": [ev("a", status="cancelled"), ev("b", summary="Moved")],
            "nextSyncToken": "sync-2",
        }
    ]
    run_sync(factory, google.settings, clock, acct_id)
    events_req = [r for r in google.calls if "events" in r.url.path][-1]
    assert events_req.url.params["syncToken"] == "sync-1"
    with factory() as s:
        rows = {e.provider_event_id: e for e in s.scalars(select(CalendarEvent))}
        assert set(rows) == {"b", "c"} and rows["b"].summary == "Moved"
        assert s.get(CalendarSyncState, (acct_id, "primary")).sync_token == "sync-2"
    b = client.get("/v1/briefings/today", headers=device.headers).json()["data"]
    assert b["sources"]["google_calendar"] == "connected"
    assert {e["summary"] for e in b["calendar"]["events"]} == {"Moved", "Event c"}


def test_410_rebuilds_and_429_retries_without_moving_cursor(
    client, device, google, factory, clock
) -> None:
    connect(client, device, google)
    with factory() as s:
        acct_id = s.scalar(select(ExternalAccount.id))
    google.pages = [{"items": [ev("a"), ev("old")], "nextSyncToken": "s1"}]
    run_sync(factory, google.settings, clock, acct_id)
    google.next_status = 429
    with pytest.raises(RetryableError):
        run_sync(factory, google.settings, clock, acct_id)
    with factory() as s:
        assert s.get(CalendarSyncState, (acct_id, "primary")).sync_token == "s1"
    google.next_status = 410
    google.pages = [{"items": [ev("a")], "nextSyncToken": "fresh"}]
    run_sync(factory, google.settings, clock, acct_id)
    with factory() as s:
        assert [e.provider_event_id for e in s.scalars(select(CalendarEvent))] == ["a"]
        st = s.get(CalendarSyncState, (acct_id, "primary"))
        assert st.sync_token == "fresh"


def test_revoked_grant_becomes_auth_required_and_disconnect_wipes(
    client, device, google, factory, clock
) -> None:
    connect(client, device, google)
    with factory.begin() as s:
        acct = s.scalar(select(ExternalAccount))
        acct.access_expires_at = clock.now() - timedelta(minutes=1)
        acct_id = acct.id
    google.token_error = "invalid_grant"
    run_sync(factory, google.settings, clock, acct_id)
    cal = next(
        i
        for i in client.get("/v1/integrations", headers=device.headers).json()["data"]
        if i["provider"] == "google_calendar"
    )
    assert cal["status"] == "auth_required" and cal["connected"] is False
    r = client.delete("/v1/integrations/google_calendar", headers=device.headers)
    assert r.status_code == 200
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(CalendarEvent)) == 0
        assert s.scalar(select(ExternalAccount.refresh_token_enc)) is None


def test_scheduler_enqueues_periodic_sync_once_per_window(
    client, device, google, factory, clock
) -> None:
    from della.jobs.runner import run_scheduler_once

    connect(client, device, google)
    run_scheduler_once(factory, clock.now, "s", google.settings)
    run_scheduler_once(factory, clock.now, "s", google.settings)
    with factory() as s:
        assert (
            s.scalar(select(func.count()).select_from(Job).where(Job.kind == "calendar.sync")) == 2
        )
