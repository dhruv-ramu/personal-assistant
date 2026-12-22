"""Projects, one level of subtasks, habits with derived streaks, location reminders, and the
weekly review message."""

from datetime import timedelta

from sqlalchemy import select

from della.jobs.runner import run_scheduler_once
from della.models import Message
from tests.conftest import Paired, create_task, idem

LA = "America/Los_Angeles"


def fresh(client, dev: Paired) -> Paired:
    """Advancing the clock expires the access token: rotate like a real app would."""
    d = client.post("/v1/auth/refresh", json={"refresh_token": dev.refresh}).json()["data"]
    return Paired(d["access_token"], d["refresh_token"], dev.device_id)


def patch(client, device, task, **body):
    return client.patch(
        f"/v1/tasks/{task['id']}",
        json=body,
        headers={**device.headers, **idem(), "If-Match": f'"{task["version"]}"'},
    )


def complete(client, device, task_id: str):
    t = client.get(f"/v1/tasks/{task_id}", headers=device.headers).json()["data"]
    r = client.post(
        f"/v1/tasks/{task_id}/complete",
        json={},
        headers={**device.headers, **idem(), "If-Match": f'"{t["version"]}"'},
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_projects_and_subtasks(client, device) -> None:
    parent = create_task(client, device, title="Move apartment", project="  Home   move ")
    assert parent["project"] == "Home move"
    sub = create_task(client, device, title="Book movers", parent_task_id=parent["id"])
    assert sub["parent_task_id"] == parent["id"]
    # One level only; no self-parenting; a parent with subtasks can't become a subtask.
    r = client.post(
        "/v1/tasks",
        json={"title": "Too deep", "parent_task_id": sub["id"]},
        headers={**device.headers, **idem()},
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_parent"
    other = create_task(client, device, title="Other")
    assert patch(client, device, parent, parent_task_id=other["id"]).status_code == 422
    # Cross-domain parent is rejected.
    r = client.post(
        "/v1/tasks",
        json={"title": "Uni sub", "parent_task_id": parent["id"], "security_domain": "university"},
        headers={**device.headers, **idem()},
    )
    assert r.status_code == 422
    detail = client.get(f"/v1/tasks/{parent['id']}", headers=device.headers).json()["data"]
    assert [s["title"] for s in detail["subtasks"]] == ["Book movers"]
    projects = client.get("/v1/tasks/projects", headers=device.headers).json()["data"]
    assert projects == [{"name": "Home move", "open": 1, "total": 1}]
    listed = client.get("/v1/tasks?view=all&project=Home%20move", headers=device.headers).json()
    assert [t["title"] for t in listed["data"]] == ["Move apartment"]
    kids = client.get(f"/v1/tasks?view=all&parent={parent['id']}", headers=device.headers).json()
    assert [t["title"] for t in kids["data"]] == ["Book movers"]


def test_location_reminder_validation(client, device) -> None:
    loc = {"label": "[Sample] Pharmacy", "latitude": 37.77, "longitude": -122.42, "on": "arrive"}
    t = create_task(client, device, title="Pick up prescription", location_reminder=loc)
    assert t["location_reminder"]["radius_m"] == 150 and t["location_reminder"]["on"] == "arrive"
    bad = {**loc, "latitude": 123}
    r = client.post(
        "/v1/tasks",
        json={"title": "x", "location_reminder": bad},
        headers={**device.headers, **idem()},
    )
    assert r.status_code == 422
    cleared = patch(client, device, t, location_reminder=None).json()["data"]
    assert cleared["location_reminder"] is None


def test_habit_needs_repeat_and_tracks_streak(client, device, clock) -> None:
    r = client.post(
        "/v1/tasks", json={"title": "Read", "is_habit": True}, headers={**device.headers, **idem()}
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "habit_needs_repeat"
    h = create_task(
        client,
        device,
        title="Read 20 pages",
        is_habit=True,
        due={"kind": "date", "on": "2027-01-05"},
        recurrence={"freq": "daily"},
    )
    habits = client.get("/v1/habits", headers=device.headers).json()["data"]
    assert habits[0]["streak"] == 0 and habits[0]["done_today"] is False
    nxt = complete(client, device, h["id"])  # Tue: on time
    habits = client.get("/v1/habits", headers=device.headers).json()["data"]
    assert habits[0]["streak"] == 1 and habits[0]["done_today"] is True
    assert habits[0]["task"]["is_habit"] is True  # the next occurrence keeps the flag
    clock.advance(timedelta(days=1))  # Wed
    device = fresh(client, device)
    complete(
        client,
        device,
        nxt["next_occurrence"]["id"]
        if nxt.get("next_occurrence")
        else client.get("/v1/habits", headers=device.headers).json()["data"][0]["task"]["id"],
    )
    habits = client.get("/v1/habits", headers=device.headers).json()["data"]
    assert habits[0]["streak"] == 2 and habits[0]["best"] == 2
    clock.advance(timedelta(days=2))  # Fri: Thursday was missed
    device = fresh(client, device)
    habits = client.get("/v1/habits", headers=device.headers).json()["data"]
    assert habits[0]["streak"] == 0 and habits[0]["best"] == 2 and not habits[0]["done_today"]


def test_weekly_review_posts_sunday_evening_once(client, device, factory, clock, settings) -> None:
    cur = client.get("/v1/settings/notifications", headers=device.headers).json()["data"]
    client.patch(
        "/v1/settings/notifications",
        json={"thread_brief_enabled": False, "thread_nudges_enabled": False},
        headers={**device.headers, **idem(), "If-Match": f'"{cur["version"]}"'},
    )
    done = create_task(client, device, title="Ship the essay")
    complete(client, device, done["id"])
    create_task(client, device, title="Plan trip", due={"kind": "date", "on": "2027-01-12"})
    # START is Tue 09:00 LA; Sunday 18:05 LA is 5 days + 9h05m later.
    clock.advance(timedelta(days=5, hours=9, minutes=5))
    for _ in range(2):
        run_scheduler_once(factory, clock.now, "s", settings)
    with factory() as s:
        bodies = [m.body for m in s.scalars(select(Message).where(Message.role == "assistant"))]
    assert len(bodies) == 1 and bodies[0].startswith("Your week in review.")
    assert "Done (1): “Ship the essay”" in bodies[0] and "Next week: 1 due." in bodies[0]
