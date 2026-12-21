"""Prompt 1 tests 5-9 and 13: persistence, idempotency, concurrency, dates, reminders, domains."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from della.app import create_app
from della.models import AuditLog, Job, ReminderInstance, TaskEvent
from tests.conftest import Paired, create_task, idem


def test_task_survives_api_restart(app, settings, clock, device: Paired) -> None:
    with TestClient(app) as c1:
        t = create_task(c1, device, title="Persist me")
    app.state.engine.dispose()  # simulate the API process going away
    fresh = create_app(settings, clock)
    with TestClient(fresh) as c2:
        r = c2.get(f"/v1/tasks/{t['id']}", headers=device.headers)
    fresh.state.engine.dispose()
    assert r.status_code == 200 and r.json()["data"]["title"] == "Persist me"


def test_idempotent_create_replays_and_conflicts(client: TestClient, device: Paired) -> None:
    headers = {**device.headers, "Idempotency-Key": "iphone-001:evt-1"}
    body = {"title": "Complete problem set", "priority": 3}
    a = client.post("/v1/tasks", json=body, headers=headers)
    b = client.post("/v1/tasks", json=body, headers=headers)
    assert a.status_code == b.status_code == 201
    assert a.json()["data"]["id"] == b.json()["data"]["id"]
    assert b.headers["Idempotent-Replayed"] == "true"
    assert len(client.get("/v1/tasks", headers=device.headers).json()["data"]) == 1
    c = client.post("/v1/tasks", json={**body, "title": "Different"}, headers=headers)
    assert c.status_code == 409 and c.json()["error"]["code"] == "idempotency_key_reused"


def test_create_requires_idempotency_key(client: TestClient, device: Paired) -> None:
    r = client.post("/v1/tasks", json={"title": "x"}, headers=device.headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "idempotency_key_required"


def test_stale_version_conflicts_and_update_is_audited(client, device, factory) -> None:
    t = create_task(client, device)
    path = f"/v1/tasks/{t['id']}"
    ok = client.patch(path, json={"priority": 4}, headers={**device.headers, "If-Match": '"1"'})
    assert ok.status_code == 200 and ok.json()["data"]["version"] == 2
    stale = client.patch(path, json={"priority": 1}, headers={**device.headers, "If-Match": "1"})
    assert stale.status_code == 409
    err = stale.json()["error"]
    assert err["code"] == "version_conflict" and err["details"]["current"]["version"] == 2
    missing = client.patch(path, json={"priority": 1}, headers=device.headers)
    assert missing.status_code == 428
    with factory() as s:
        actions = [
            a.action for a in s.scalars(select(AuditLog).where(AuditLog.object_id == t["id"]))
        ]
        events = [
            e.event_type for e in s.scalars(select(TaskEvent).where(TaskEvent.task_id == t["id"]))
        ]
    assert "task.update" in actions and events == ["created", "updated"]


def test_date_only_due_round_trips_as_date(client: TestClient, device: Paired) -> None:
    t = create_task(
        client,
        device,
        due={"kind": "date", "on": "2027-01-08", "timezone": "America/Los_Angeles"},
        reminder_policy="date_only_morning",
    )
    assert t["due"] == {
        "kind": "date",
        "at": None,
        "on": "2027-01-08",
        "timezone": "America/Los_Angeles",
        "floating": False,
    }
    # reminder planned at the configured local time, the due date itself untouched
    assert t["reminders"][0]["fire_at"].startswith("2027-01-08T17:00:00")


def test_datetime_due_normalizes(client: TestClient, device: Paired) -> None:
    t = create_task(
        client,
        device,
        due={
            "kind": "datetime",
            "at": "2027-01-08T18:00:00-08:00",
            "timezone": "America/Los_Angeles",
        },
    )
    assert t["due"]["at"] == "2027-01-09T02:00:00Z"


def test_datetime_without_timezone_rejected(client: TestClient, device: Paired) -> None:
    r = client.post(
        "/v1/tasks",
        json={"title": "x", "due": {"kind": "datetime", "at": "2027-01-08T18:00:00-08:00"}},
        headers={**device.headers, **idem()},
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "timezone_required"


def test_overdue_is_computed(client: TestClient, device: Paired, clock) -> None:
    t = create_task(
        client,
        device,
        due={
            "kind": "datetime",
            "at": "2027-01-05T09:10:00-08:00",
            "timezone": "America/Los_Angeles",
        },
    )
    assert t["is_overdue"] is False and t["state"] == "planned"
    clock.advance(timedelta(minutes=11))
    t2 = client.get(f"/v1/tasks/{t['id']}", headers=device.headers).json()["data"]
    assert t2["is_overdue"] is True and t2["state"] == "planned"


def test_completion_cancels_reminders_and_keeps_history(client, device, factory) -> None:
    t = create_task(
        client,
        device,
        due={
            "kind": "datetime",
            "at": "2027-01-06T18:00:00-08:00",
            "timezone": "America/Los_Angeles",
        },
        reminder_policy="at_deadline",
    )
    r = client.post(f"/v1/tasks/{t['id']}/complete", headers={**device.headers, "If-Match": "1"})
    assert r.status_code == 200 and r.json()["data"]["state"] == "completed"
    with factory() as s:
        inst = s.scalars(select(ReminderInstance).where(ReminderInstance.task_id == t["id"])).all()
        assert [i.state for i in inst] == ["cancelled"]
        job = s.get(Job, inst[0].job_id)
        assert job is not None and job.state == "cancelled"
        events = [
            e.event_type for e in s.scalars(select(TaskEvent).where(TaskEvent.task_id == t["id"]))
        ]
    assert events == ["created", "completed"]
    reopen = client.post(
        f"/v1/tasks/{t['id']}/reopen",
        json={"reason": "not done"},
        headers={**device.headers, "If-Match": "2"},
    )
    assert reopen.status_code == 200 and reopen.json()["data"]["state"] == "planned"
    detail = client.get(f"/v1/tasks/{t['id']}", headers=device.headers).json()["data"]
    assert [r["state"] for r in detail["reminders"]] == ["cancelled", "scheduled"]


def test_reschedule_supersedes_old_reminder(client, device) -> None:
    t = create_task(
        client,
        device,
        due={"kind": "date", "on": "2027-01-08"},
        reminder_policy="date_only_morning",
    )
    client.patch(
        f"/v1/tasks/{t['id']}",
        json={"due": {"kind": "date", "on": "2027-01-09"}},
        headers={**device.headers, "If-Match": "1"},
    )
    detail = client.get(f"/v1/tasks/{t['id']}", headers=device.headers).json()["data"]
    assert [r["state"] for r in detail["reminders"]] == ["superseded", "scheduled"]
    assert detail["reminders"][1]["task_version"] == 2


def test_domain_unauthorized_fetch_returns_nothing(client, device, factory) -> None:
    from della.models import AccessGrant, SecurityDomain

    secret = create_task(client, device, title="Consulting work", security_domain="professional")
    mine = create_task(client, device, title="Groceries")
    with factory.begin() as s:
        dom = s.scalar(select(SecurityDomain).where(SecurityDomain.slug == "professional"))
        g = s.scalar(select(AccessGrant).where(AccessGrant.domain_id == dom.id))
        g.revoked_at = g.granted_at
    ids = [t["id"] for t in client.get("/v1/tasks?view=all", headers=device.headers).json()["data"]]
    assert ids == [mine["id"]]
    assert client.get(f"/v1/tasks/{secret['id']}", headers=device.headers).status_code == 404
    r = client.post(
        "/v1/tasks",
        json={"title": "x", "security_domain": "professional"},
        headers={**device.headers, **idem()},
    )
    assert r.status_code == 403
    r = client.get("/v1/tasks?domain=professional", headers=device.headers)
    assert r.status_code == 403


def test_views_and_pagination(client, device) -> None:
    create_task(client, device, title="today", due={"kind": "date", "on": "2027-01-05"})
    create_task(client, device, title="later", due={"kind": "date", "on": "2027-01-20"})
    create_task(client, device, title="someday")
    today = [
        t["title"]
        for t in client.get("/v1/tasks?view=today", headers=device.headers).json()["data"]
    ]
    upcoming = [
        t["title"]
        for t in client.get("/v1/tasks?view=upcoming", headers=device.headers).json()["data"]
    ]
    assert today == ["today"] and upcoming == ["later"]
    page1 = client.get("/v1/tasks?view=all&limit=2", headers=device.headers).json()
    assert len(page1["data"]) == 2 and page1["meta"]["next_cursor"]
    page2 = client.get(
        f"/v1/tasks?view=all&limit=2&cursor={page1['meta']['next_cursor']}", headers=device.headers
    ).json()
    assert len(page2["data"]) == 1 and page2["meta"]["next_cursor"] is None


def test_idempotent_patch_and_complete_with_keys(client, device) -> None:
    """Regression: scopes with path UUIDs overflowed a varchar(80) column (found by Swift E2E)."""
    t = create_task(client, device)
    h = {**device.headers, "If-Match": "1", "Idempotency-Key": "ios:" + "a" * 60}
    a = client.patch(f"/v1/tasks/{t['id']}", json={"priority": 4}, headers=h)
    b = client.patch(f"/v1/tasks/{t['id']}", json={"priority": 4}, headers=h)
    assert a.status_code == b.status_code == 200
    assert b.headers["Idempotent-Replayed"] == "true" and b.json()["data"]["version"] == 2
    c = client.post(
        f"/v1/tasks/{t['id']}/complete",
        headers={**device.headers, "If-Match": "2", "Idempotency-Key": "done-1"},
    )
    assert c.status_code == 200
