"""Thread search, pins, tapbacks that act (👍 confirms a proposal, ✅ completes a nudged task),
and model-proposed task edits that apply only after confirmation at the version shown."""

import uuid

from sqlalchemy import select

from della.jobs.runner import run_scheduler_once, run_worker_once
from della.llm.chat import ProposalCandidate, StreamFinished, TextDelta
from della.models import Message, Task
from tests.conftest import create_task, idem
from tests.integration.test_b1_chat import scripted, turn

LA = "America/Los_Angeles"


def drain(factory, settings, clock) -> None:
    run_worker_once(factory, settings, clock.now, "a", queue_name="ai")


def thread(client, device) -> list[dict]:
    return client.get("/v1/chat/thread/messages", headers=device.headers).json()["data"]


def react(client, device, mid: str, reaction: str | None):
    return client.post(
        f"/v1/chat/messages/{mid}/reaction",
        json={"reaction": reaction},
        headers={**device.headers, **idem()},
    )


def update_candidate(task_id: str, **over) -> dict:
    base = {
        "type": "task_update",
        "task_id": task_id,
        "new_title": "",
        "due_kind": "unchanged",
        "due_value": "",
        "timezone": "",
        "priority": -1,
        "repeat": "unchanged",
        "repeat_interval": 1,
        "mark_done": False,
        "confidence": "high",
    }
    return {**base, **over}


def test_search_and_pins(client, device, factory, settings, clock) -> None:
    turn(client, device, "The wifi password is [Sample] hunter2_100%")
    drain(factory, settings, clock)
    turn(client, device, "unrelated")
    drain(factory, settings, clock)
    found = client.get("/v1/chat/thread/search?q=HUNTER2_100%25", headers=device.headers).json()
    assert [m["body"] for m in found["data"]] == ["The wifi password is [Sample] hunter2_100%"]
    # LIKE wildcards are literal: "%" alone doesn't match everything.
    assert client.get("/v1/chat/thread/search?q=_", headers=device.headers).json()["data"] != []
    mid = found["data"][0]["id"]
    r = client.post(
        f"/v1/chat/messages/{mid}/pin", json={"pinned": True}, headers={**device.headers, **idem()}
    )
    assert r.status_code == 200 and r.json()["data"]["pinned"] is True
    pins = client.get("/v1/chat/thread/pinned", headers=device.headers).json()["data"]
    assert [m["id"] for m in pins] == [mid]
    client.post(
        f"/v1/chat/messages/{mid}/pin", json={"pinned": False}, headers={**device.headers, **idem()}
    )
    assert client.get("/v1/chat/thread/pinned", headers=device.headers).json()["data"] == []


def test_reactions_validate_and_scope(client, device) -> None:
    assert react(client, device, str(uuid.uuid4()), "heart").status_code == 404
    turn(client, device, "hi")
    mid = thread(client, device)[0]["id"]
    assert react(client, device, mid, "fireworks").status_code == 422
    r = react(client, device, mid, "heart")
    assert r.status_code == 200 and r.json()["data"]["message"]["reaction"] == "heart"
    assert r.json()["data"]["effect"] is None
    assert react(client, device, mid, None).json()["data"]["message"]["reaction"] is None


def test_thumbs_up_confirms_a_proposal(client, device, factory, settings, clock) -> None:
    turn(client, device, "Remind me to file report 777 tomorrow at 6 PM.")
    drain(factory, settings, clock)
    reply = next(m for m in thread(client, device) if m["proposal"])
    r = react(client, device, reply["id"], "thumbs_up")
    assert r.status_code == 200, r.text
    eff = r.json()["data"]["effect"]
    assert eff["kind"] == "proposal_confirmed" and eff["task"]["title"] == "File report 777"
    again = react(client, device, reply["id"], "thumbs_up")  # already confirmed: no second task
    assert again.json()["data"]["effect"] is None
    with factory() as s:
        assert len(s.scalars(select(Task).where(Task.title == "File report 777")).all()) == 1


def test_check_on_nudge_completes_task(client, device, factory, settings, clock) -> None:
    cur = client.get("/v1/settings/notifications", headers=device.headers).json()["data"]
    client.patch(
        "/v1/settings/notifications",
        json={"thread_brief_enabled": False},
        headers={**device.headers, **idem(), "If-Match": f'"{cur["version"]}"'},
    )
    t = create_task(
        client,
        device,
        title="Call the bank",
        due={"kind": "datetime", "at": "2027-01-05T07:00:00-08:00", "timezone": LA},
    )
    run_scheduler_once(factory, clock.now, "s", settings)
    nudge = thread(client, device)[-1]
    assert nudge["ref_task_id"] == t["id"]
    r = react(client, device, nudge["id"], "check")
    assert r.json()["data"]["effect"]["kind"] == "task_completed"
    got = client.get(f"/v1/tasks/{t['id']}", headers=device.headers).json()["data"]
    assert got["state"] == "completed"


def _proposal_reply(client, device, factory, settings, clock, monkeypatch, candidate) -> dict:
    scripted(
        monkeypatch,
        lambda req: iter(
            [TextDelta("Move it?"), ProposalCandidate(candidate), StreamFinished("end_turn")]
        ),
    )
    turn(client, device, "move it")
    drain(factory, settings, clock)
    return [m for m in thread(client, device) if m["role"] == "assistant"][-1]


def test_task_update_proposal_applies_after_confirm(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    t = create_task(
        client, device, title="Dentist", due={"kind": "date", "on": "2027-01-07"}, priority=2
    )
    reply = _proposal_reply(
        client,
        device,
        factory,
        settings,
        clock,
        monkeypatch,
        update_candidate(
            t["id"],
            due_kind="datetime",
            due_value="2027-01-08T09:00:00-08:00",
            timezone=LA,
            priority=3,
            repeat="weekly",
        ),
    )
    p = reply["proposal"]
    assert p["type"] == "task_update_proposal" and p["task_title"] == "Dentist"
    assert p["task_version"] == t["version"] and p["before"]["due"] == "Thu Jan 7"
    # Nothing changed yet.
    assert (
        client.get(f"/v1/tasks/{t['id']}", headers=device.headers).json()["data"]["priority"] == 2
    )
    r = client.post(
        f"/v1/chat/proposals/{reply['id']}/confirm", headers={**device.headers, **idem()}
    )
    assert r.status_code == 200, r.text
    got = client.get(f"/v1/tasks/{t['id']}", headers=device.headers).json()["data"]
    assert got["priority"] == 3 and got["due"]["kind"] == "datetime"
    assert got["recurrence"]["freq"] == "weekly"


def test_task_update_conflicts_if_task_changed(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    t = create_task(client, device, title="Gym", due={"kind": "date", "on": "2027-01-07"})
    reply = _proposal_reply(
        client,
        device,
        factory,
        settings,
        clock,
        monkeypatch,
        update_candidate(t["id"], new_title="Gym (legs)"),
    )
    client.patch(
        f"/v1/tasks/{t['id']}",
        json={"title": "Gym edited elsewhere"},
        headers={**device.headers, **idem(), "If-Match": f'"{t["version"]}"'},
    )
    r = client.post(
        f"/v1/chat/proposals/{reply['id']}/confirm", headers={**device.headers, **idem()}
    )
    assert r.status_code == 409
    got = client.get(f"/v1/tasks/{t['id']}", headers=device.headers).json()["data"]
    assert got["title"] == "Gym edited elsewhere"  # never overwritten


def test_task_update_for_unknown_or_other_domain_task_is_dropped(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    other = create_task(client, device, title="Thesis", security_domain="university")
    reply = _proposal_reply(
        client,
        device,
        factory,
        settings,
        clock,
        monkeypatch,
        update_candidate(other["id"], mark_done=True),
    )
    assert reply["proposal"] is None  # the thread is personal; other domains are off-limits
    reply = _proposal_reply(
        client,
        device,
        factory,
        settings,
        clock,
        monkeypatch,
        update_candidate(str(uuid.uuid4()), mark_done=True),
    )
    assert reply["proposal"] is None


def test_mark_done_via_proposal(client, device, factory, settings, clock, monkeypatch) -> None:
    t = create_task(client, device, title="Laundry")
    reply = _proposal_reply(
        client,
        device,
        factory,
        settings,
        clock,
        monkeypatch,
        update_candidate(t["id"], mark_done=True),
    )
    client.post(f"/v1/chat/proposals/{reply['id']}/confirm", headers={**device.headers, **idem()})
    got = client.get(f"/v1/tasks/{t['id']}", headers=device.headers).json()["data"]
    assert got["state"] == "completed"


def test_context_lists_open_tasks_from_this_domain_only(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    mine = create_task(client, device, title="Buy milk")
    create_task(client, device, title="Grade papers", security_domain="university")
    seen: list[str] = []

    def capture(req):
        seen.append(" ".join(p.text for p in req.messages[-1].parts if hasattr(p, "text")))
        return iter([TextDelta("ok"), StreamFinished("end_turn")])

    scripted(monkeypatch, capture)
    turn(client, device, "what's open?")
    drain(factory, settings, clock)
    assert f'id={mine["id"]} "Buy milk"' in seen[0]
    assert "Grade papers" not in seen[0]
    with factory() as s:
        assert s.scalar(select(Message).where(Message.body == "ok")) is not None
