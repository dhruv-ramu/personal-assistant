"""Chat persistence and Prompt 1 test 12: the model never writes; only confirmed tools do."""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from della.jobs.runner import run_worker_once
from della.models import IngestionEvent, Memory, Task
from tests.conftest import Paired


def send(client: TestClient, dev: Paired, body: str, cmid: uuid.UUID | None = None):
    cmid = cmid or uuid.uuid4()
    return client.post(
        "/v1/chat/messages",
        headers=dev.headers,
        json={"client_message_id": str(cmid), "body": body},
    )


def test_message_persisted_before_receipt_and_deduped(client, device, factory) -> None:
    cmid = uuid.uuid4()
    a = send(client, device, "hello", cmid)
    b = send(client, device, "hello", cmid)  # offline-outbox retry
    assert a.status_code == 201 and a.json()["data"]["receipt"] == "persisted"
    assert a.json()["data"]["id"] == b.json()["data"]["id"]
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(IngestionEvent)) == 1
    msgs = client.get("/v1/chat/messages", headers=device.headers).json()["data"]
    # The reply placeholder exists immediately (pending) so the stream has a stable message id.
    assert [(m["role"], m["body"], m["status"]) for m in msgs] == [
        ("user", "hello", "completed"),
        ("assistant", "", "pending"),
    ]


def test_mock_reply_labelled_and_paged(client, device, factory, settings, clock) -> None:
    send(client, device, "What is due Friday?")
    run_worker_once(factory, settings, clock.now, "w")
    msgs = client.get("/v1/chat/messages", headers=device.headers).json()
    roles = [(m["role"], m["is_mock"]) for m in msgs["data"]]
    assert roles == [("user", False), ("assistant", True)]
    assert msgs["data"][1]["body"].startswith("Development mock model")
    after = client.get(
        f"/v1/chat/messages?after_seq={msgs['meta']['next_cursor']}", headers=device.headers
    ).json()["data"]
    assert after == []


def test_model_proposal_never_writes_until_confirmed(
    client, device, factory, settings, clock
) -> None:
    send(client, device, "Remind me to submit the draft tomorrow at 6 PM.")
    run_worker_once(factory, settings, clock.now, "w")
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(Task)) == 0
    reply = client.get("/v1/chat/messages", headers=device.headers).json()["data"][-1]
    assert reply["proposal"]["type"] == "task_proposal" and reply["proposal_state"] == "proposed"
    r = client.post(f"/v1/chat/proposals/{reply['id']}/confirm", headers=device.headers)
    assert r.status_code == 200
    task = r.json()["data"]["task"]
    assert task["title"] == "Submit the draft" and task["source"]["kind"] == "chat_proposal"
    assert task["due"]["at"] == "2027-01-07T02:00:00Z"
    again = client.post(f"/v1/chat/proposals/{reply['id']}/confirm", headers=device.headers)
    assert again.status_code == 409
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(Task)) == 1


def test_memory_proposal_confirm_records_provenance(
    client, device, factory, settings, clock
) -> None:
    send(client, device, "Remember the spare key is in the top drawer")
    run_worker_once(factory, settings, clock.now, "w")
    reply = client.get("/v1/chat/messages", headers=device.headers).json()["data"][-1]
    assert reply["proposal"]["type"] == "memory_proposal"
    client.post(f"/v1/chat/proposals/{reply['id']}/confirm", headers=device.headers)
    with factory() as s:
        mem = s.scalar(select(Memory))
        assert mem.source_confidence == "user_confirmed" and mem.source_message_id is not None


def test_invalid_model_output_is_rejected_not_written(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    from della.llm import mock_chat
    from della.llm.chat import ProposalCandidate, StreamFinished, TextDelta

    def bad(self, request):
        yield TextDelta("Sure.")
        yield ProposalCandidate(
            {
                "type": "task",
                "title": "x",
                "due_kind": "datetime",
                "due_value": "not-a-date",
                "timezone": "Nowhere/Zone",
                "priority": 2,
                "confidence": "high",
            }
        )
        yield StreamFinished("end_turn")

    monkeypatch.setattr(mock_chat.MockChatProvider, "stream_chat", bad)
    send(client, device, "anything")
    run_worker_once(factory, settings, clock.now, "w")
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(Task)) == 0
    msgs = client.get("/v1/chat/messages", headers=device.headers).json()["data"]
    assert [(m["role"], m["status"], m["proposal"]) for m in msgs] == [
        ("user", "completed", None),
        ("assistant", "completed", None),
    ]


def test_clarification_and_dismiss(client, device, factory, settings, clock) -> None:
    send(client, device, "Remind me to call the bank")
    run_worker_once(factory, settings, clock.now, "w")
    reply = client.get("/v1/chat/messages", headers=device.headers).json()["data"][-1]
    assert reply["proposal"] is None and "When should" in reply["body"]
    r = client.post(f"/v1/chat/proposals/{reply['id']}/confirm", headers=device.headers)
    assert r.status_code == 404


def test_confirm_with_idempotency_key_replays(client, device, factory, settings, clock) -> None:
    send(client, device, "Remind me to stretch today at 5 PM")
    run_worker_once(factory, settings, clock.now, "w")
    reply = client.get("/v1/chat/messages", headers=device.headers).json()["data"][-1]
    h = {**device.headers, "Idempotency-Key": f"confirm:{reply['id']}"}
    a = client.post(f"/v1/chat/proposals/{reply['id']}/confirm", headers=h)
    b = client.post(f"/v1/chat/proposals/{reply['id']}/confirm", headers=h)
    assert a.status_code == b.status_code == 200
    assert a.json()["data"]["side_effect_ids"] == b.json()["data"]["side_effect_ids"]
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(Task)) == 1
