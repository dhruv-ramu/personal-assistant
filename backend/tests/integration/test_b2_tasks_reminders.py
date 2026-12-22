"""Gate B2 integration tests against Postgres: tasks, reminders, schedule, receipts, status.

IDs refer to docs/implementation/PROMPT_3_TEST_REPORT.md. Fixed clock: Tue 5 Jan 2027 09:00 LA."""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from della.db import transaction
from della.jobs import queue
from della.jobs.handlers import JobContext, reminder_fire
from della.jobs.runner import run_scheduler_once, run_worker_once
from della.models import (
    AuditLog,
    Job,
    NotificationAttempt,
    NotificationInteraction,
    ReminderInstance,
    ScheduleRevision,
    Task,
)
from tests.conftest import Paired, create_task, idem, new_code, pair

LA = "America/Los_Angeles"
DUE = {"kind": "datetime", "at": "2027-01-08T16:00:00-08:00", "timezone": LA}


def at(client: TestClient, clock: Any, dev: Paired, when: datetime) -> Paired:
    """Move the fixed clock (possibly days ahead) and refresh the device's access token, as the
    app would after its 15-minute token expired."""
    clock.set(when)
    r = client.post("/v1/auth/refresh", json={"refresh_token": dev.refresh})
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    return Paired(d["access_token"], d["refresh_token"], dev.device_id)


def live(client: TestClient, dev: Paired, task_id: str) -> list[dict[str, Any]]:
    r = client.get(f"/v1/tasks/{task_id}/reminders", headers=dev.headers)
    assert r.status_code == 200, r.text
    return [x for x in r.json()["data"] if x["state"] == "scheduled"]


def act(client: TestClient, dev: Paired, rid: str, action: str, **body: Any) -> Any:
    body.setdefault("client_event_id", str(uuid.uuid4()))
    return client.post(f"/v1/reminders/{rid}/{action}", json=body, headers=dev.headers)


def schedule(client: TestClient, dev: Paired) -> dict[str, Any]:
    r = client.get("/v1/notifications/schedule", headers=dev.headers)
    assert r.status_code == 200, r.text
    return r.json()["data"]


# ---------------------------------------------------------------- tasks and time


def test_t01_timed_task_utc_and_zone_and_standard_reminders(client, device) -> None:
    t = create_task(
        client,
        device,
        title="Submit project report",
        priority="high",
        due=DUE,
        reminder_policy="standard",
    )
    assert t["due"]["at"] == "2027-01-09T00:00:00Z" and t["due"]["timezone"] == LA
    assert t["priority"] == 3 and t["priority_label"] == "high"
    fires = [r["fire_at"] for r in t["reminders"]]
    assert fires == ["2027-01-08T00:00:00Z", "2027-01-08T23:00:00Z"]  # 1 day, 1 hour before
    assert t["reminder_summary"]["upcoming_count"] == 2


def test_t02_date_only_has_no_instant_and_no_surprise_reminder(client, device, factory) -> None:
    t = create_task(
        client,
        device,
        title="Complete readings",
        due={"kind": "date_only", "on": "2027-01-08", "timezone": LA},
    )
    assert t["due"] == {
        "kind": "date",
        "at": None,
        "on": "2027-01-08",
        "timezone": LA,
        "floating": False,
    }
    assert t["reminders"] == []  # date-only alert is off unless chosen
    with factory() as s:
        row = s.get(Task, uuid.UUID(t["id"]))
        assert row is not None and row.due_at is None and str(row.due_date) == "2027-01-08"


def test_t08_complete_invalidates_reminders_and_keeps_history(client, device, factory) -> None:
    t = create_task(client, device, due=DUE)
    r = client.post(f"/v1/tasks/{t['id']}/complete", headers={**device.headers, "If-Match": "1"})
    assert r.status_code == 200
    # Regression (found by demo_gate_b2.sh): the response must reflect the cancellation.
    assert r.json()["data"]["reminder_summary"]["upcoming_count"] == 0
    with factory() as s:
        states = s.scalars(
            select(ReminderInstance.state).where(ReminderInstance.task_id == uuid.UUID(t["id"]))
        ).all()
        jobs = s.scalars(select(Job.state).where(Job.kind == "reminder.fire")).all()
    assert set(states) == {"cancelled"} and set(jobs) == {"cancelled"}
    assert schedule(client, device)["items"] == []
    again = client.post(
        f"/v1/tasks/{t['id']}/complete", headers={**device.headers, "If-Match": "2"}
    )
    assert again.status_code == 409 and again.json()["error"]["code"] == "already_completed"


def test_t09_reopen_replans_with_current_policy(client, device) -> None:
    t = create_task(client, device, due=DUE)
    client.post(f"/v1/tasks/{t['id']}/complete", headers={**device.headers, "If-Match": "1"})
    r = client.post(
        f"/v1/tasks/{t['id']}/reopen",
        json={"reason": "not done"},
        headers={**device.headers, "If-Match": "2"},
    )
    assert r.status_code == 200 and r.json()["data"]["version"] == 3
    assert len(live(client, device, t["id"])) == 2


def test_t10_stale_update_conflicts_without_side_effects(client, device, factory) -> None:
    t = create_task(client, device, due=DUE)
    ok = client.patch(
        f"/v1/tasks/{t['id']}",
        json={"title": "Renamed"},
        headers={**device.headers, "If-Match": "1"},
    )
    assert ok.status_code == 200
    with factory() as s:
        before = s.scalar(select(func.count()).select_from(ReminderInstance))
        revs = s.scalar(select(func.count()).select_from(ScheduleRevision))
    stale = client.patch(
        f"/v1/tasks/{t['id']}",
        json={"due": {"kind": "datetime", "at": "2027-01-10T16:00:00-08:00", "timezone": LA}},
        headers={**device.headers, "If-Match": "1"},
    )
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "version_conflict"
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(ReminderInstance)) == before
        assert s.scalar(select(func.count()).select_from(ScheduleRevision)) == revs


def test_t11_idempotent_create_with_reminders(client, device, factory) -> None:
    h = {**device.headers, "Idempotency-Key": "ios:create-1"}
    a = client.post("/v1/tasks", json={"title": "Once", "due": DUE}, headers=h)
    b = client.post("/v1/tasks", json={"title": "Once", "due": DUE}, headers=h)
    assert a.json()["data"]["id"] == b.json()["data"]["id"]
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(Task)) == 1
        assert s.scalar(select(func.count()).select_from(ReminderInstance)) == 2
    c = client.post("/v1/tasks", json={"title": "Changed", "due": DUE}, headers=h)
    assert c.status_code == 409


def test_t12_other_device_without_domain_cannot_touch_reminders(
    client, device, factory, settings, clock
) -> None:
    from della.models import AccessGrant, SecurityDomain

    t = create_task(client, device, title="Consulting", security_domain="professional", due=DUE)
    rid = t["reminders"][0]["id"]
    other = pair(client, new_code(factory, settings, clock), "Second phone")
    with factory.begin() as s:
        dom = s.scalar(select(SecurityDomain).where(SecurityDomain.slug == "professional"))
        g = s.scalar(
            select(AccessGrant).where(
                AccessGrant.domain_id == dom.id, AccessGrant.device_id == uuid.UUID(other.device_id)
            )
        )
        g.revoked_at = g.granted_at
    assert client.get(f"/v1/tasks/{t['id']}", headers=other.headers).status_code == 404
    assert client.get(f"/v1/tasks/{t['id']}/reminders", headers=other.headers).status_code == 404
    r = act(client, other, rid, "acknowledge")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    assert schedule(client, other)["items"] == []
    assert len(schedule(client, device)["items"]) == 2


def test_t13_overdue_is_computed_not_stored(client, device, clock) -> None:
    t = create_task(client, device, due={"kind": "date", "on": "2027-01-05", "timezone": LA})
    device = at(client, clock, device, datetime(2027, 1, 6, 7, 59, tzinfo=UTC))  # 23:59 LA
    assert (
        client.get(f"/v1/tasks/{t['id']}", headers=device.headers).json()["data"]["is_overdue"]
        is False
    )
    device = at(client, clock, device, datetime(2027, 1, 6, 8, 0, 1, tzinfo=UTC))  # next day
    d = client.get(f"/v1/tasks/{t['id']}", headers=device.headers).json()["data"]
    assert d["is_overdue"] is True and d["state"] == "planned"


def test_t14_manual_remind_at_without_due(client, device, clock) -> None:
    at = (clock.now() + timedelta(hours=2)).isoformat()
    t = create_task(client, device, title="Call back", remind_at=at)
    assert t["due"]["kind"] == "none"
    assert [(r["kind"], r["state"]) for r in t["reminders"]] == [("manual", "scheduled")]


def test_invalid_inputs_are_typed(client, device) -> None:
    def post(body: dict[str, Any]) -> Any:
        return client.post("/v1/tasks", json=body, headers={**device.headers, **idem()})

    r = post(
        {"title": "x", "due": {"kind": "datetime", "at": "2027-03-14T02:30:00", "timezone": LA}}
    )
    assert r.json()["error"]["code"] == "nonexistent_local_time"
    r = post({"title": "x", "due": {"kind": "date", "on": "3027-01-01"}})
    assert r.json()["error"]["code"] == "invalid_due_date"
    r = post({"title": "x", "reminder_policy": "every_minute"})
    assert r.json()["error"]["code"] == "unknown_reminder_policy"
    r = post({"title": "x", "priority": "urgent!!"})
    assert r.status_code == 422


# ---------------------------------------------------------------- generation (T18-T24)


def test_t18_reschedule_supersedes_atomically_and_bumps_revision(client, device, factory) -> None:
    t = create_task(client, device, due=DUE)
    rev0 = schedule(client, device)["schedule_revision"]
    old_ids = {r["id"] for r in live(client, device, t["id"])}
    for i, day in enumerate(("2027-01-10", "2027-01-11"), start=1):
        r = client.patch(
            f"/v1/tasks/{t['id']}",
            json={"due": {"kind": "datetime", "at": f"{day}T16:00:00-08:00", "timezone": LA}},
            headers={**device.headers, "If-Match": str(i)},
        )
        assert r.status_code == 200
    now_live = live(client, device, t["id"])
    assert len(now_live) == 2 and all(r["task_version"] == 3 for r in now_live)
    assert not old_ids & {r["id"] for r in now_live}
    assert schedule(client, device)["schedule_revision"] == rev0 + 2
    with factory() as s:
        pending = s.scalars(
            select(Job).where(Job.kind == "reminder.fire", Job.state == "pending")
        ).all()
    assert {str(j.payload_json["reminder_instance_id"]) for j in pending} == {
        r["id"] for r in now_live
    }


def test_t19_completion_during_claim_makes_job_noop(client, device, factory, settings, clock):
    t = create_task(client, device, due=DUE, reminder_policy="minimal")
    device = at(client, clock, device, datetime(2027, 1, 8, 23, 31, tzinfo=UTC))
    with transaction(factory) as s:
        leased = queue.lease(s, worker_id="w", now=clock.now(), lease_seconds=60)
    assert len(leased) == 1
    client.post(f"/v1/tasks/{t['id']}/complete", headers={**device.headers, "If-Match": "1"})
    reminder_fire(JobContext(factory, settings, clock.now), leased[0].payload)
    with factory() as s:
        inst = s.scalar(select(ReminderInstance))
        assert inst is not None and inst.state == "cancelled" and inst.fired_at is None
        assert s.scalars(select(NotificationAttempt)).all() == []


def test_t20_t21_concurrent_workers_and_crash_reclaim(client, device, factory, settings, clock):
    for i in range(6):
        create_task(client, device, title=f"T{i}", due=DUE, reminder_policy="minimal")
    clock.set(datetime(2027, 1, 8, 23, 31, tzinfo=UTC))
    got: list[list[Any]] = []

    def grab(name: str) -> None:
        with transaction(factory) as s:
            got.append(queue.lease(s, worker_id=name, now=clock.now(), lease_seconds=60, limit=6))

    threads = [threading.Thread(target=grab, args=(f"w{i}",)) for i in range(3)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    ids = [j.id for batch in got for j in batch]
    assert len(ids) == len(set(ids)) == 6  # nobody claimed the same job twice
    # Every worker "crashes": leases expire, scheduler reclaims, a fresh worker finishes them.
    clock.advance(timedelta(minutes=2))
    assert run_scheduler_once(factory, clock.now, "sched")["retry"] == 6
    assert run_worker_once(factory, settings, clock.now, "fresh", batch=10) == 6
    with factory() as s:
        assert set(s.scalars(select(ReminderInstance.state))) == {"fired"}


def test_t22_repeated_execution_does_not_duplicate(client, device, factory, settings, clock):
    create_task(client, device, due=DUE, reminder_policy="minimal")
    settings = settings.model_copy(update={"notification_sink": "mock"})
    clock.set(datetime(2027, 1, 8, 23, 31, tzinfo=UTC))
    with factory() as s:
        payload = s.scalar(select(Job).where(Job.kind == "reminder.fire")).payload_json
    ctx = JobContext(factory, settings, clock.now)
    reminder_fire(ctx, payload)
    reminder_fire(ctx, payload)  # redelivery after a lost ack
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(NotificationAttempt)) == 1
        assert s.scalar(select(ReminderInstance.state)) == "fired"


def test_t23_retry_backoff_and_dead_letter(factory, settings, clock) -> None:
    from della.jobs.handlers import RetryableError, TerminalError
    from della.models import DeadLetter

    with transaction(factory) as s:
        queue.enqueue(
            s,
            kind="test.flaky",
            payload={},
            run_at=clock.now(),
            idempotency_key="flaky",
            now=clock.now(),
            max_attempts=2,
        )
        queue.enqueue(
            s,
            kind="test.fatal",
            payload={},
            run_at=clock.now(),
            idempotency_key="fatal",
            now=clock.now(),
        )

    def flaky(ctx: Any, p: Any) -> None:
        raise RetryableError("temporary")

    def fatal(ctx: Any, p: Any) -> None:
        raise TerminalError("bad payload")

    handlers = {"test.flaky": flaky, "test.fatal": fatal}
    run_worker_once(factory, settings, clock.now, "w", handlers=handlers)
    with factory() as s:
        flaky_job = s.scalar(select(Job).where(Job.idempotency_key == "flaky"))
        assert flaky_job.state == "retry" and flaky_job.run_at > clock.now()
        assert s.scalar(select(Job.state).where(Job.idempotency_key == "fatal")) == "dead"
    clock.advance(timedelta(hours=2))
    run_worker_once(factory, settings, clock.now, "w", handlers=handlers)
    with factory() as s:
        assert s.scalar(select(Job.state).where(Job.idempotency_key == "flaky")) == "dead"
        assert s.scalar(select(func.count()).select_from(DeadLetter)) == 2


def test_t24_without_apns_nothing_claims_delivery(client, device, factory, settings, clock):
    create_task(client, device, due=DUE, reminder_policy="minimal")
    device = at(client, clock, device, datetime(2027, 1, 8, 23, 31, tzinfo=UTC))
    run_worker_once(factory, settings, clock.now, "w")
    with factory() as s:
        assert s.scalar(select(ReminderInstance.state)) == "fired"
        assert s.scalars(select(NotificationAttempt)).all() == []  # no fake "sent" row
    # APNs flag on without an adapter -> recorded as not_configured, never accepted/delivered.
    create_task(
        client,
        device,
        title="b",
        due={**DUE, "at": "2027-01-09T16:00:00-08:00"},
        reminder_policy="minimal",
    )
    device = at(client, clock, device, datetime(2027, 1, 9, 23, 31, tzinfo=UTC))
    run_worker_once(factory, settings.model_copy(update={"apns_enabled": True}), clock.now, "w")
    with factory() as s:
        att = s.scalars(select(NotificationAttempt)).all()
    assert [(a.channel, a.state) for a in att] == [("apns", "not_configured")]
    st = client.get("/v1/notifications/status", headers=device.headers).json()["data"]
    assert st["remote_push"]["status"] == "not_configured"
    assert "deliver" not in str(st).lower() or "not" in st["note"].lower()


# ---------------------------------------------------------------- escalation and caps


def test_t26_escalation_cancelled_by_acknowledgement(client, device) -> None:
    t = create_task(client, device, due=DUE, priority=3, reminder_policy="high_attention")
    rems = live(client, device, t["id"])
    parent = next(r for r in rems if r["escalation_stage"] == 0 and r["offset_minutes"] == 120)
    child = next(r for r in rems if r["parent_id"] == parent["id"])
    assert child["kind"] == "escalation"
    r = act(client, device, parent["id"], "acknowledge")
    assert r.json()["data"]["outcome"] == "applied"
    states = {
        x["id"]: x["state"]
        for x in client.get(f"/v1/tasks/{t['id']}/reminders", headers=device.headers).json()["data"]
    }
    assert states[parent["id"]] == "acknowledged" and states[child["id"]] == "cancelled"


def test_t27_owner_daily_cap(client, device, settings, app) -> None:
    app.state.ctx.settings = settings.model_copy(update={"reminder_max_per_owner_per_day": 3})
    for i in range(3):
        create_task(client, device, title=f"t{i}", remind_at=f"2027-01-06T1{i}:00:00-08:00")
    t = create_task(client, device, title="over", remind_at="2027-01-06T14:00:00-08:00")
    assert t["reminders"] == []


# ---------------------------------------------------------------- interactions (T36/T37/T39)


def test_t36_acknowledge_is_idempotent_and_not_completion(client, device, factory) -> None:
    t = create_task(client, device, due=DUE)
    rid = t["reminders"][0]["id"]
    ev = str(uuid.uuid4())
    a = act(client, device, rid, "acknowledge", client_event_id=ev, base_task_version=1)
    b = act(client, device, rid, "acknowledge", client_event_id=ev, base_task_version=1)
    assert a.status_code == b.status_code == 200
    assert a.json()["data"]["outcome"] == "applied" and b.json()["data"]["replayed"] is True
    c = act(client, device, rid, "acknowledge")  # a different event: explicit no-op
    assert c.json()["data"]["outcome"] == "noop"
    task = client.get(f"/v1/tasks/{t['id']}", headers=device.headers).json()["data"]
    assert task["state"] == "planned" and task["version"] == 1
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(NotificationInteraction)) == 2
        assert (
            s.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == "reminder.acknowledge")
            )
            == 2
        )
    d = act(client, device, rid, "snooze", client_event_id=ev, duration_minutes=15)
    assert d.status_code == 409  # same event id reused for a different action


def test_t37_snooze_creates_one_instance_and_keeps_due(client, device, clock) -> None:
    t = create_task(client, device, due=DUE)
    rid = t["reminders"][0]["id"]
    ev = str(uuid.uuid4())
    r = act(client, device, rid, "snooze", client_event_id=ev, duration_minutes=15)
    data = r.json()["data"]
    assert data["outcome"] == "applied" and data["task_due_changed"] is False
    assert data["next_fire_at"] == (clock.now() + timedelta(minutes=15)).isoformat().replace(
        "+00:00", "Z"
    )
    again = act(client, device, rid, "snooze", client_event_id=ev, duration_minutes=15)
    assert again.json()["data"]["new_reminder"]["id"] == data["new_reminder"]["id"]
    other = act(client, device, rid, "snooze", duration_minutes=15)
    assert other.json()["data"]["outcome"] == "noop"
    snoozes = [x for x in live(client, device, t["id"]) if x["kind"] == "snooze"]
    assert len(snoozes) == 1
    task = client.get(f"/v1/tasks/{t['id']}", headers=device.headers).json()["data"]
    assert task["due"]["at"] == "2027-01-09T00:00:00Z" and task["version"] == 1
    for bad in (0, -5, 100000):
        r = act(client, device, rid, "snooze", duration_minutes=bad)
        assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_snooze"


def test_t39_offline_action_against_changed_task_is_stale(client, device) -> None:
    t = create_task(client, device, due=DUE)
    rid = t["reminders"][0]["id"]
    # Owner reschedules on another device; this phone's queued snooze arrives afterwards.
    client.patch(
        f"/v1/tasks/{t['id']}",
        json={"due": {**DUE, "at": "2027-01-12T16:00:00-08:00"}},
        headers={**device.headers, "If-Match": "1"},
    )
    r = act(client, device, rid, "snooze", duration_minutes=15, base_task_version=1)
    d = r.json()["data"]
    assert d["outcome"] == "stale" and d["reason"] == "reminder_superseded"
    assert d["task"]["changed_since_client"] is True and d["new_reminder"] is None
    assert not [x for x in live(client, device, t["id"]) if x["kind"] == "snooze"]
    client.post(f"/v1/tasks/{t['id']}/complete", headers={**device.headers, "If-Match": "2"})
    rid2 = client.get(f"/v1/tasks/{t['id']}/reminders", headers=device.headers).json()["data"][-1]
    r = act(client, device, rid2["id"], "acknowledge")
    assert r.json()["data"]["reason"] == "task_already_completed"


def test_concurrent_duplicate_actions_apply_once(client, device, factory) -> None:
    t = create_task(client, device, due=DUE)
    rid = t["reminders"][0]["id"]
    ev = str(uuid.uuid4())
    out: list[int] = []

    def go() -> None:
        out.append(
            act(client, device, rid, "snooze", client_event_id=ev, duration_minutes=15).status_code
        )

    ths = [threading.Thread(target=go) for _ in range(4)]
    for th in ths:
        th.start()
    for th in ths:
        th.join()
    assert out == [200] * 4
    with factory() as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(ReminderInstance)
                .where(ReminderInstance.kind == "snooze")
            )
            == 1
        )


# ---------------------------------------------------------------- schedule, receipts, status


def test_schedule_is_bounded_redacted_and_versioned(client, device, settings, app) -> None:
    app.state.ctx.settings = settings.model_copy(
        update={"reminder_max_local_pending": 3, "reminder_high_priority_reserve": 1}
    )
    for i in range(4):
        create_task(
            client,
            device,
            title=f"Secret project {i}",
            remind_at=(f"2027-01-0{6 + i}T10:00:00-08:00"),
        )
    sch = schedule(client, device)
    assert sch["counts"] == {
        "pending_in_horizon": 4,
        "pending_beyond_horizon": 0,
        "selected_for_device": 3,
        "omitted_by_cap": 1,
    }
    item = sch["items"][0]
    assert item["request_id"] == f"della.rem.{item['reminder_id']}"
    # T41: default privacy setting hides titles; nothing secret in identifiers.
    assert item["display_title"] == "Della reminder" and "Secret" not in str(sch)
    r = client.get("/v1/settings/notifications", headers=device.headers)
    v = r.json()["data"]["version"]
    client.patch(
        "/v1/settings/notifications",
        json={"redact_on_lock_screen": False},
        headers={**device.headers, "If-Match": str(v)},
    )
    assert schedule(client, device)["items"][0]["display_title"].startswith("Secret project")


def receipt(client: TestClient, dev: Paired, rev: int, scheduled: list[str], **kw: Any) -> Any:
    body = {
        "client_event_id": str(uuid.uuid4()),
        "schedule_revision": rev,
        "permission": "authorized",
        "observed_at": "2027-01-05T17:00:04Z",
        "scheduled": scheduled,
        "pending_count": len(scheduled),
        **kw,
    }
    return client.post("/v1/notifications/client-receipts", json=body, headers=dev.headers)


def test_receipts_record_local_scheduling_and_status(client, device, factory, clock) -> None:
    st = client.get("/v1/notifications/status", headers=device.headers).json()["data"]
    assert st["local"]["this_device"]["status"] == "not_set_up"
    assert st["coverage"] == "none_verified"
    create_task(client, device, due=DUE)
    sch = schedule(client, device)
    ids = [i["request_id"] for i in sch["items"]]
    r = receipt(client, device, sch["schedule_revision"], ids)
    assert r.json()["data"] == {
        "recorded": 2,
        "already_recorded": 0,
        "rejected": 0,
        "current_revision": sch["schedule_revision"],
        "stale": False,
    }
    r2 = receipt(client, device, sch["schedule_revision"], ids)
    assert r2.json()["data"]["already_recorded"] == 2
    with factory() as s:
        att = s.scalars(select(NotificationAttempt)).all()
    assert {(a.channel, a.state) for a in att} == {("local_iphone", "local_schedule_confirmed")}
    st = client.get("/v1/notifications/status", headers=device.headers).json()["data"]
    assert st["local"]["this_device"]["status"] == "in_sync" and st["coverage"] == "local_iphone"
    # T43: a day without a fresh receipt -> stale, coverage no longer claimed.
    device = at(client, clock, device, clock.now() + timedelta(hours=25))
    st = client.get("/v1/notifications/status", headers=device.headers).json()["data"]
    assert st["local"]["this_device"]["status"] == "stale" and st["coverage"] == "none_verified"


def test_t30_permission_denied_is_reported(client, device) -> None:
    sch = schedule(client, device)
    receipt(client, device, sch["schedule_revision"], [], permission="denied")
    st = client.get("/v1/notifications/status", headers=device.headers).json()["data"]
    assert st["local"]["this_device"]["status"] == "permission_denied"
    assert st["coverage"] == "none_verified"


def test_t51_forged_receipts_rejected_without_leaking(client, device, factory, settings, clock):
    t = create_task(client, device, due=DUE)
    rid = t["reminders"][0]["request_id"]
    other = pair(client, new_code(factory, settings, clock), "Other")
    r = receipt(client, other, 0, [rid], device_id=device.device_id)
    assert r.status_code == 404  # may not report for another device
    r = receipt(client, device, 0, [f"della.rem.{uuid.uuid4()}", "not-a-della-id"])
    assert r.json()["data"]["rejected"] == 2 and r.json()["data"]["recorded"] == 0
    r = receipt(client, device, 10_000, [])
    assert r.status_code == 422


def test_settings_change_replans_and_version_conflicts(client, device) -> None:
    t = create_task(client, device, due=DUE)
    assert len(live(client, device, t["id"])) == 2
    s0 = client.get("/v1/settings/notifications", headers=device.headers).json()["data"]
    r = client.patch(
        "/v1/settings/notifications",
        json={"default_timed_policy": "minimal"},
        headers={**device.headers, "If-Match": str(s0["version"])},
    )
    assert r.status_code == 200 and r.json()["data"]["replanned_tasks"] == 1
    assert [x["offset_minutes"] for x in live(client, device, t["id"])] == [30]
    stale = client.patch(
        "/v1/settings/notifications",
        json={"quiet_enabled": True},
        headers={**device.headers, "If-Match": str(s0["version"])},
    )
    assert stale.status_code == 409
    on = client.patch(
        "/v1/settings/notifications",
        json={"morning_checkin_enabled": True},
        headers={**device.headers, "If-Match": str(s0["version"] + 1)},
    )
    assert on.status_code == 200 and on.json()["data"]["morning_checkin"]["enabled"] is True


def test_policy_edit_replans_only_its_tasks(client, device) -> None:
    a = create_task(client, device, title="std", due=DUE)
    b = create_task(client, device, title="min", due=DUE, reminder_policy="minimal")
    pols = {
        p["slug"]: p
        for p in client.get("/v1/reminder-policies", headers=device.headers).json()["data"]
    }
    assert list(pols)[:4] == ["none", "minimal", "standard", "high_attention"]
    r = client.patch(
        "/v1/reminder-policies/standard",
        json={"offsets_minutes": [180]},
        headers={**device.headers, "If-Match": str(pols["standard"]["version"])},
    )
    assert r.status_code == 200 and r.json()["data"]["replanned_tasks"] == 1
    assert [x["offset_minutes"] for x in live(client, device, a["id"])] == [180]
    assert [x["offset_minutes"] for x in live(client, device, b["id"])] == [30]


def test_preview_matches_what_saving_schedules(client, device) -> None:
    body = {"due": DUE, "priority": "high", "reminder_policy": "standard"}
    p = client.post("/v1/reminders/preview", json=body, headers=device.headers).json()["data"]
    t = create_task(client, device, title="x", **body)
    assert [r["fire_at"] for r in p["reminders"]] == [r["fire_at"] for r in t["reminders"]]
    none = client.post(
        "/v1/reminders/preview",
        json={"due": {"kind": "date", "on": "2027-01-08"}},
        headers=device.headers,
    ).json()["data"]
    assert none["reminders"] == [] and none["note"] == "No timed reminder scheduled."


# ---------------------------------------------------------------- health (T28) and rollback (T53)


def test_t28_scheduler_and_worker_staleness_detected_separately(
    client, device, factory, settings, clock
) -> None:
    from tests.conftest import MONITOR

    run_scheduler_once(factory, clock.now, "s")
    run_worker_once(factory, settings, clock.now, "w")
    h = {"X-Monitor-Token": MONITOR}
    body = client.get("/health/worker", headers=h).json()
    assert body["reminders"]["status"] in ("ready", "degraded")
    clock.advance(timedelta(minutes=5))
    run_worker_once(factory, settings, clock.now, "w")  # worker alive, scheduler silent
    r = client.get("/health/worker", headers=h)
    assert client.get("/health/live").status_code == 200  # API is up regardless
    body = r.json()
    assert r.status_code == 503 and body["reminders"]["status"] == "degraded"
    assert "scheduler_stalled" in body["reminders"]["reasons"]
    assert "worker_stalled" not in body["reminders"]["reasons"]
    clock.advance(timedelta(minutes=5))
    run_scheduler_once(factory, clock.now, "s")  # scheduler alive, worker silent
    body = client.get("/health/worker", headers=h).json()
    assert body["reminders"]["reasons"][0] == "worker_stalled"


def test_t53_rollback_leaves_no_orphans(app, device, factory, monkeypatch) -> None:
    from della.domain import tasks as tasks_mod

    def boom(*a: Any, **k: Any) -> None:
        raise RuntimeError("simulated failure after reminders were planned")

    monkeypatch.setattr(tasks_mod.audit, "record", boom)
    client = TestClient(app, raise_server_exceptions=False)
    r = client.post(
        "/v1/tasks", json={"title": "x", "due": DUE}, headers={**device.headers, **idem()}
    )
    assert r.status_code == 500
    with factory() as s:
        for model in (Task, ReminderInstance, Job, ScheduleRevision):
            assert s.scalar(select(func.count()).select_from(model)) == 0


def test_repeated_receipts_survive_prepared_statements(client, device) -> None:
    """Regression: psycopg prepares a statement after 5 runs on one connection; the ON CONFLICT
    index predicate must still match the partial unique index (found in the simulator run)."""
    create_task(client, device, due=DUE)
    sch = schedule(client, device)
    ids = [i["request_id"] for i in sch["items"]]
    for _ in range(8):
        r = receipt(client, device, sch["schedule_revision"], ids)
        assert r.status_code == 200, r.text
