"""One continuous iMessage-style thread: turns without a conversation join it; history spans
earlier separate chats; it is created once per owner, even under retries."""

import uuid

from sqlalchemy import func, select

from della.jobs.runner import run_worker_once
from della.models import Conversation
from tests.integration.test_b1_chat import turn


def drain(factory, settings, clock) -> None:
    run_worker_once(factory, settings, clock.now, "a", queue_name="ai")


def test_turns_without_conversation_share_one_thread(
    client, device, factory, settings, clock
) -> None:
    a = turn(client, device, "first")
    drain(factory, settings, clock)
    b = turn(client, device, "second")
    assert a.status_code == 202 and b.status_code == 202
    assert a.json()["data"]["conversation_id"] == b.json()["data"]["conversation_id"]
    t = client.get("/v1/chat/thread", headers=device.headers).json()["data"]
    assert t["id"] == a.json()["data"]["conversation_id"] and t["title"] == "Della"
    with factory() as s:
        assert (
            s.scalar(select(func.count()).select_from(Conversation).where(Conversation.is_primary))
            == 1
        )


def test_thread_is_stable_and_retry_safe(client, device) -> None:
    first = client.get("/v1/chat/thread", headers=device.headers).json()["data"]["id"]
    assert client.get("/v1/chat/thread", headers=device.headers).json()["data"]["id"] == first
    cid = uuid.uuid4()
    r1 = turn(client, device, "hello", cid=cid)
    r2 = turn(client, device, "hello", cid=cid)  # offline-outbox retry
    assert r1.json()["data"]["conversation_id"] == first
    assert r1.json()["data"]["run_id"] == r2.json()["data"]["run_id"]


def test_existing_chat_is_adopted_and_history_is_contiguous(
    client, device, factory, settings, clock
) -> None:
    old = client.post(
        "/v1/chat/conversations",
        json={"title": "Old chat"},
        headers={**device.headers, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert old.status_code in (200, 201)
    old_id = old.json()["data"]["id"]
    turn(client, device, "in the old chat", conv=old_id)
    drain(factory, settings, clock)
    # The most recent personal chat becomes the thread, so nothing is lost.
    assert client.get("/v1/chat/thread", headers=device.headers).json()["data"]["id"] == old_id
    assert turn(client, device, "in the thread").status_code == 202
    msgs = client.get("/v1/chat/thread/messages", headers=device.headers).json()
    bodies = [m["body"] for m in msgs["data"] if m["role"] == "user"]
    assert bodies == ["in the old chat", "in the thread"]
    seqs = [m["seq"] for m in msgs["data"]]
    assert seqs == sorted(seqs)
    newer = client.get(
        f"/v1/chat/thread/messages?after_seq={seqs[-1]}", headers=device.headers
    ).json()["data"]
    assert newer == []


def test_thread_requires_auth(client) -> None:
    assert client.get("/v1/chat/thread").status_code == 401
    assert client.get("/v1/chat/thread/messages").status_code == 401
