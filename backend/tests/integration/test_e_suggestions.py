"""Gate E: rule-based proactive suggestions with explanations, cooldowns and a shown cap."""

from __future__ import annotations

import uuid
from datetime import timedelta

from tests.conftest import create_task, idem


def get(client, dev):  # type: ignore[no-untyped-def]
    r = client.get("/v1/suggestions", headers=dev.headers)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_rules_explain_themselves_and_dismiss_has_cooldown(client, device, factory, clock) -> None:
    from della.models import Memory, Task

    soon = create_task(
        client,
        device,
        title="Pay rent",
        due={
            "kind": "datetime",
            "at": "2027-01-06T10:00:00-08:00",
            "timezone": "America/Los_Angeles",
        },
        reminder_policy="none",
    )
    create_task(
        client,
        device,
        title="Ignored",
        due={
            "kind": "datetime",
            "at": "2027-01-06T10:00:00-08:00",
            "timezone": "America/Los_Angeles",
        },
    )
    old = create_task(client, device, title="Old thing", due={"kind": "date", "on": "2026-12-28"})
    wait = create_task(client, device, title="Hear back from landlord", state="waiting")
    m = client.post(
        "/v1/memories",
        json={
            "kind": "spatial",
            "subject": "spare key",
            "predicate": "last_reported_location",
            "object": "blue pot",
        },
        headers={**device.headers, **idem()},
    ).json()["data"]
    with factory.begin() as s:
        s.get(Task, uuid.UUID(wait["id"])).updated_at = clock.now() - timedelta(days=9)
        mem = s.get(Memory, uuid.UUID(m["id"]))
        mem.last_confirmed_at = mem.recorded_at = clock.now() - timedelta(days=120)
    d = get(client, device)
    by_rule = {x["rule"]: x for x in d["suggestions"]}
    assert set(by_rule) == {
        "deadline_no_reminder",
        "stale_overdue",
        "waiting_followup",
        "memory_reconfirm",
    }
    assert (
        by_rule["deadline_no_reminder"]["task"]["id"] == soon["id"]
    )  # the one with reminders isn't
    assert by_rule["stale_overdue"]["task"]["id"] == old["id"]
    assert all(x["why"].startswith("Rule:") for x in d["suggestions"])
    assert d["suggestions"][0]["rule"] == "deadline_no_reminder"  # priority order
    key = by_rule["memory_reconfirm"]["key"]
    r = client.post(f"/v1/suggestions/{key}/dismiss", headers=device.headers)
    assert r.status_code == 200
    d2 = get(client, device)
    assert "memory_reconfirm" not in {x["rule"] for x in d2["suggestions"]}
    assert d2["hidden_by_cooldown"] == 1
    bad = client.post("/v1/suggestions/nonsense/dismiss", headers=device.headers)
    assert bad.status_code == 422


def test_shown_cap_and_undated_backlog(client, device, factory, clock) -> None:
    from della.models import Task

    ids = [create_task(client, device, title=f"Someday {i}")["id"] for i in range(3)]
    for i in range(6):
        create_task(client, device, title=f"Late {i}", due={"kind": "date", "on": f"2026-12-2{i}"})
    with factory.begin() as s:
        for i in ids:
            s.get(Task, uuid.UUID(i)).created_at = clock.now() - timedelta(days=20)
    d = get(client, device)
    # 6 stale-overdue + 1 undated-backlog = 7 candidates; only 5 shown, highest priority first.
    assert len(d["suggestions"]) == 5 and d["total"] == 7
    assert {x["rule"] for x in d["suggestions"]} == {"stale_overdue"}
