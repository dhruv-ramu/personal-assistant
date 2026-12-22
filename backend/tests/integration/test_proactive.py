"""Della writes first (ADR-0007): rule-written brief, wrap-up and overdue nudges in the thread.
Posted once, quiet hours win, late briefs are skipped, personal domain only, no model calls."""

from datetime import timedelta

from sqlalchemy import func, select

from della.jobs.runner import run_scheduler_once
from della.models import AIRun, Message, ProactivePost
from tests.conftest import create_task, idem

LA = "America/Los_Angeles"
# START is Tue 5 Jan 2027, 09:00 in Los Angeles; the brief defaults to 08:00.


def tick(factory, clock, settings) -> None:
    run_scheduler_once(factory, clock.now, "s", settings)


def thread(factory) -> list[dict]:
    # Straight from the database: advancing the clock expires the device's access token.
    with factory() as s:
        rows = s.scalars(select(Message).order_by(Message.seq)).all()
        return [
            {"role": m.role, "body": m.body, "status": m.status, "is_mock": m.is_mock} for m in rows
        ]


def patch(client, device, **fields) -> None:
    cur = client.get("/v1/settings/notifications", headers=device.headers).json()["data"]
    r = client.patch(
        "/v1/settings/notifications",
        json=fields,
        headers={**device.headers, **idem(), "If-Match": f'"{cur["version"]}"'},
    )
    assert r.status_code == 200, r.text


def test_morning_brief_posted_once_with_todays_tasks(
    client, device, factory, clock, settings
) -> None:
    create_task(
        client,
        device,
        title="Water the plants",
        due={"kind": "datetime", "at": "2027-01-05T17:00:00-08:00", "timezone": LA},
    )
    create_task(client, device, title="Pay rent", due={"kind": "date", "on": "2027-01-04"})
    create_task(
        client,
        device,
        title="Exam prep",
        security_domain="university",
        due={"kind": "date", "on": "2027-01-05"},
    )
    tick(factory, clock, settings)
    tick(factory, clock, settings)  # a second tick never posts again
    msgs = [m for m in thread(factory) if m["role"] == "assistant"]
    assert len(msgs) == 1
    body = msgs[0]["body"]
    assert body.startswith("Good morning.")
    assert "“Water the plants” (5:00 PM)" in body and "Overdue (1): “Pay rent”" in body
    assert "Exam prep" not in body  # the thread is personal; other domains stay out
    assert msgs[0]["status"] == "completed" and msgs[0]["is_mock"] is False
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(AIRun)) == 0  # no model call
        assert s.scalar(select(func.count()).select_from(ProactivePost)) == 1


def test_late_brief_is_skipped(client, device, factory, clock, settings) -> None:
    clock.advance(timedelta(hours=3, minutes=30))  # 12:30 local: too late for a morning brief
    tick(factory, clock, settings)
    assert thread(factory) == []


def test_quiet_hours_hold_the_brief(client, device, factory, clock, settings) -> None:
    patch(client, device, quiet_enabled=True, quiet_start="22:00", quiet_end="09:30")
    tick(factory, clock, settings)
    assert thread(factory) == []
    clock.advance(timedelta(minutes=45))  # 09:45: quiet hours over, still within 3 h of 08:00
    tick(factory, clock, settings)
    assert len(thread(factory)) == 1


def test_brief_can_be_turned_off_and_wrap_on(client, device, factory, clock, settings) -> None:
    patch(
        client,
        device,
        thread_brief_enabled=False,
        thread_wrap_enabled=True,
        thread_wrap_time="20:00",
    )
    got = client.get("/v1/settings/notifications", headers=device.headers).json()["data"]
    assert got["thread"] == {
        "brief_enabled": False,
        "brief_time": "08:00",
        "wrap_enabled": True,
        "wrap_time": "20:00",
        "nudges_enabled": True,
        "weekly_enabled": True,
    }
    tick(factory, clock, settings)
    assert thread(factory) == []
    clock.advance(timedelta(hours=11, minutes=5))  # 20:05 local
    tick(factory, clock, settings)
    msgs = thread(factory)
    assert len(msgs) == 1 and "No tasks were marked done today." in msgs[0]["body"]


def test_overdue_nudges_once_capped_and_not_on_top_of_reminder(
    client, device, factory, clock, settings
) -> None:
    patch(client, device, thread_brief_enabled=False)
    for i, hhmm in enumerate(["07:00", "07:15", "07:30", "07:45"]):
        create_task(
            client,
            device,
            title=f"Late {i}",
            due={"kind": "datetime", "at": f"2027-01-05T{hhmm}:00-08:00", "timezone": LA},
        )
    create_task(
        client,
        device,
        title="Just due",
        due={"kind": "datetime", "at": "2027-01-05T08:45:00-08:00", "timezone": LA},
    )
    tick(factory, clock, settings)
    tick(factory, clock, settings)
    bodies = [m["body"] for m in thread(factory)]
    assert len(bodies) == 3  # daily cap
    assert bodies[0] == (
        "“Late 0” was due at 7:00 AM. Is it done, or should we find a new time? "
        "(React ✅ to mark it done.)"
    )
    assert not any("Just due" in b for b in bodies)  # 15 min late: the reminder covers it


def test_completed_task_is_not_nudged(client, device, factory, clock, settings) -> None:
    patch(client, device, thread_brief_enabled=False)
    t = create_task(
        client,
        device,
        title="Done already",
        due={"kind": "datetime", "at": "2027-01-05T07:00:00-08:00", "timezone": LA},
    )
    r = client.post(
        f"/v1/tasks/{t['id']}/complete",
        json={},
        headers={**device.headers, **idem(), "If-Match": f'"{t["version"]}"'},
    )
    assert r.status_code == 200, r.text
    tick(factory, clock, settings)
    assert thread(factory) == []
