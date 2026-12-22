"""Gate B3: recurring tasks, daily plan, check-in schedule."""

from __future__ import annotations

import threading
import uuid
from typing import Any

from sqlalchemy import func, select

from della.models import Task
from tests.conftest import create_task

LA = "America/Los_Angeles"


def complete(client, dev, t: dict[str, Any], key: str | None = None):  # type: ignore[no-untyped-def]
    h = {**dev.headers, "If-Match": str(t["version"])}
    if key:
        h["Idempotency-Key"] = key
    return client.post(f"/v1/tasks/{t['id']}/complete", headers=h)


def test_completing_an_occurrence_creates_only_the_next(client, device, factory) -> None:
    t = create_task(
        client,
        device,
        title="Water plants",
        due={"kind": "datetime", "at": "2027-01-06T09:00:00-08:00", "timezone": LA},
        recurrence={"freq": "weekly", "count": 3},
    )
    assert t["recurrence"]["description"] == "Weekly, 3 times" and t["occurrence_index"] == 0
    r = complete(client, device, t)
    assert r.status_code == 200 and r.json()["data"]["state"] == "completed"
    nxt = [
        x
        for x in client.get("/v1/tasks?view=open", headers=device.headers).json()["data"]
        if x["series_id"] == t["series_id"]
    ]
    assert len(nxt) == 1 and nxt[0]["state"] == "planned"
    assert nxt[0]["due"]["at"] == "2027-01-13T17:00:00Z" and nxt[0]["occurrence_index"] == 1
    assert (
        nxt[0]["source"]["kind"] == "recurrence"
        and nxt[0]["reminder_summary"]["upcoming_count"] > 0
    )
    third = complete(
        client,
        device,
        client.get(f"/v1/tasks/{nxt[0]['id']}", headers=device.headers).json()["data"],
    )
    assert third.status_code == 200
    # count=3 reached after the third occurrence: completing it creates nothing.
    last = [
        x
        for x in client.get("/v1/tasks?view=open", headers=device.headers).json()["data"]
        if x["series_id"] == t["series_id"]
    ]
    assert len(last) == 1
    complete(client, device, last[0])
    with factory() as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(Task)
                .where(Task.series_id == uuid.UUID(t["series_id"]))
            )
            == 3
        )


def test_reopen_and_recomplete_never_duplicates(client, device, factory) -> None:
    t = create_task(
        client,
        device,
        due={"kind": "date", "on": "2027-01-31", "timezone": LA},
        recurrence={"freq": "monthly"},
    )
    complete(client, device, t)
    client.post(
        f"/v1/tasks/{t['id']}/reopen",
        json={"reason": "oops"},
        headers={**device.headers, "If-Match": "2"},
    )
    complete(client, device, {**t, "version": 3})
    with factory() as s:
        rows = s.scalars(select(Task).where(Task.series_id == uuid.UUID(t["series_id"]))).all()
    assert sorted(str(r.due_date) for r in rows) == ["2027-01-31", "2027-02-28"]


def test_concurrent_duplicate_completion_spawns_once(client, device, factory) -> None:
    t = create_task(
        client, device, due={"kind": "date", "on": "2027-01-08"}, recurrence={"freq": "daily"}
    )
    codes: list[int] = []

    def go() -> None:
        codes.append(complete(client, device, t, key="done-1").status_code)

    ths = [threading.Thread(target=go) for _ in range(3)]
    for th in ths:
        th.start()
    for th in ths:
        th.join()
    assert all(c in (200, 409) for c in codes) and 200 in codes
    with factory() as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(Task)
                .where(Task.series_id == uuid.UUID(t["series_id"]))
            )
            == 2
        )


def test_recurrence_requires_due_and_can_be_stopped(client, device) -> None:
    r = client.post(
        "/v1/tasks",
        json={"title": "x", "recurrence": {"freq": "daily"}},
        headers={**device.headers, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_recurrence"
    t = create_task(
        client, device, due={"kind": "date", "on": "2027-01-08"}, recurrence={"freq": "daily"}
    )
    p = client.patch(
        f"/v1/tasks/{t['id']}",
        json={"recurrence": None},
        headers={**device.headers, "If-Match": "1"},
    )
    assert p.status_code == 200 and p.json()["data"]["recurrence"] is None
    complete(client, device, p.json()["data"])
    open_ = client.get("/v1/tasks?view=open", headers=device.headers).json()["data"]
    assert open_ == []


def test_plan_suggests_then_owner_confirms_and_reviews(client, device) -> None:
    over = create_task(client, device, title="Overdue", due={"kind": "date", "on": "2027-01-04"})
    today = create_task(client, device, title="Today", due={"kind": "date", "on": "2027-01-05"})
    create_task(client, device, title="Later low", due={"kind": "date", "on": "2027-01-09"})
    g = client.get("/v1/plans/2027-01-05", headers=device.headers).json()["data"]
    assert g["plan"] is None and [x["title"] for x in g["suggested"]] == ["Overdue", "Today"]
    put = client.put(
        "/v1/plans/2027-01-05", json={"task_ids": [today["id"], over["id"]]}, headers=device.headers
    )
    plan = put.json()["data"]["plan"]
    assert [x["title"] for x in plan["tasks"]] == ["Today", "Overdue"] and plan["version"] == 1
    # Nothing about the tasks changed by planning.
    assert (
        client.get(f"/v1/tasks/{today['id']}", headers=device.headers).json()["data"]["version"]
        == 1
    )
    stale = client.put(
        "/v1/plans/2027-01-05", json={"task_ids": []}, headers={**device.headers, "If-Match": "7"}
    )
    assert stale.status_code == 409
    rv = client.post("/v1/plans/2027-01-05/review", headers=device.headers).json()["data"]
    assert rv["plan"]["reviewed_at"] is not None
    bad = client.put(
        "/v1/plans/2027-01-05", json={"task_ids": [str(uuid.uuid4())]}, headers=device.headers
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "unknown_task"
    far = client.put("/v1/plans/2027-03-01", json={"task_ids": []}, headers=device.headers)
    assert far.json()["error"]["code"] == "invalid_plan_date"


def test_check_ins_are_opt_in_finite_and_dated(client, device) -> None:
    sch = client.get("/v1/notifications/schedule", headers=device.headers).json()["data"]
    assert sch["check_ins"] == []
    v = client.get("/v1/settings/notifications", headers=device.headers).json()["data"]["version"]
    r = client.patch(
        "/v1/settings/notifications",
        json={"morning_checkin_enabled": True, "evening_review_enabled": True},
        headers={**device.headers, "If-Match": str(v)},
    )
    assert r.status_code == 200
    sch2 = client.get("/v1/notifications/schedule", headers=device.headers).json()["data"]
    assert sch2["schedule_revision"] > sch["schedule_revision"]
    ids = [c["request_id"] for c in sch2["check_ins"]]
    # Clock is 09:00 LA on Jan 5: today's 08:30 check-in already passed; 20:30 review hasn't.
    assert ids[0] == "della.checkin.evening_review.2027-01-05"
    assert "della.checkin.morning_checkin.2027-01-05" not in ids
    assert len(ids) == 14 and len(set(ids)) == 14
    assert sch2["check_ins"][1]["fire_at"] == "2027-01-06T16:30:00Z"  # 08:30 LA
