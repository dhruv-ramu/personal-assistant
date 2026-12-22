"""Gate B1 chat, streaming, idempotency, cancellation and budget tests (B1-01 … B1-22)."""

from __future__ import annotations

import json
import threading
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select

from della.db import transaction
from della.jobs import queue
from della.jobs.handlers import JobContext
from della.jobs.runner import run_worker_once
from della.llm import generation, mock_chat
from della.llm.chat import (
    ProposalCandidate,
    ProviderError,
    StreamFinished,
    TextDelta,
    UsageUpdate,
)
from della.models import AIRun, AIRunEvent, AIUsageLedger, Message
from tests.conftest import Paired


def turn(
    client: TestClient,
    dev: Paired,
    text: str,
    *,
    conv: str | None = None,
    key: str | None = None,
    cid: uuid.UUID | None = None,
    **extra: Any,
):
    cid = cid or uuid.uuid4()
    body = {"client_event_id": str(cid), "text": text, **extra}
    if conv:
        body["conversation_id"] = conv
    return client.post(
        "/v1/chat/turns", json=body, headers={**dev.headers, "Idempotency-Key": key or f"t:{cid}"}
    )


def sse(client: TestClient, dev: Paired, run_id: str, after: int = 0) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    with client.stream(
        "GET", f"/v1/chat/runs/{run_id}/events?after={after}", headers=dev.headers
    ) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        cur: dict[str, Any] = {}
        for line in r.iter_lines():
            if line.startswith("id: "):
                cur["id"] = int(line[4:])
            elif line.startswith("event: "):
                cur["event"] = line[7:]
            elif line.startswith("data: "):
                cur["data"] = json.loads(line[6:])
            elif line == "" and cur:
                events.append(cur)
                if cur.get("event") in ("run_completed", "run_failed", "run_cancelled"):
                    break
                cur = {}
    return events


def scripted(monkeypatch, events_factory) -> list[int]:
    calls: list[int] = []

    def stream_chat(self, request):
        calls.append(1)
        yield from events_factory(request)

    monkeypatch.setattr(mock_chat.MockChatProvider, "stream_chat", stream_chat)
    return calls


# ---------------------------------------------------------------- security


def test_b1_01_unauthenticated_denied(client, device) -> None:
    r = turn(client, device, "hi").json()["data"]
    for path in (
        "/v1/chat/conversations",
        f"/v1/chat/conversations/{r['conversation_id']}/messages",
        f"/v1/chat/runs/{r['run_id']}",
        f"/v1/chat/runs/{r['run_id']}/events",
        "/v1/ai/usage",
        "/v1/ai/status",
    ):
        assert client.get(path).status_code == 401, path
    assert (
        client.post(
            "/v1/chat/turns", json={"client_event_id": str(uuid.uuid4()), "text": "x"}
        ).status_code
        == 401
    )


def test_b1_03_client_cannot_send_system_role_and_key_never_leaks(
    client, device, settings, caplog
) -> None:
    r = client.post(
        "/v1/chat/turns",
        headers={**device.headers, "Idempotency-Key": "k"},
        json={"client_event_id": str(uuid.uuid4()), "text": "x", "role": "system"},
    )
    assert r.status_code == 422
    secret = "fake-provider-key-for-tests-000000"
    settings.ai_provider = "anthropic"
    settings.anthropic_api_key = SecretStr(secret)
    settings.model_lane_balanced = "claude-sonnet-5-5"
    bodies = [
        client.get("/v1/ai/status", headers=device.headers).text,
        client.get("/v1/ai/usage", headers=device.headers).text,
        turn(client, device, "x", requested_model_lane="deep").text,
    ]
    assert all(secret not in b for b in bodies)
    assert secret not in caplog.text


# ---------------------------------------------------------------- persistence / idempotency


def test_b1_08_duplicate_turn_same_run_one_generation(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    calls = scripted(monkeypatch, lambda req: iter([TextDelta("ok"), StreamFinished("end_turn")]))
    cid = uuid.uuid4()
    a = turn(client, device, "hello", cid=cid, key="same")
    b = turn(client, device, "hello", cid=cid, key="same")
    c = turn(client, device, "hello", cid=cid, key="different-key-same-event")  # outbox retry
    assert a.status_code == b.status_code == c.status_code == 202
    assert a.json()["data"]["run_id"] == b.json()["data"]["run_id"] == c.json()["data"]["run_id"]
    run_worker_once(factory, settings, clock.now, "w")
    run_worker_once(factory, settings, clock.now, "w")
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(AIRun)) == 1
        assert (
            s.scalar(select(func.count()).select_from(Message).where(Message.role == "user")) == 1
        )
    assert calls == [1]


def test_b1_09_same_key_different_body_conflicts(client, device) -> None:
    assert turn(client, device, "one", key="k1").status_code == 202
    r = turn(client, device, "two", key="k1")
    assert r.status_code == 409 and r.json()["error"]["code"] == "idempotency_key_reused"


def test_b1_10_stream_is_ordered_and_canonical_text_persisted(
    client, device, factory, settings, clock
) -> None:
    r = turn(client, device, "Remind me to submit the draft tomorrow at 6 PM.").json()["data"]
    assert r["run_state"] == "queued"
    run_worker_once(factory, settings, clock.now, "w")
    events = sse(client, device, r["run_id"])
    seqs = [e["id"] for e in events]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs) and seqs[0] == 1
    types = [e["event"] for e in events]
    assert types[0] == "run_queued" and types[1] == "run_started" and types[-1] == "run_completed"
    streamed = "".join(e["data"]["text"] for e in events if e["event"] == "text_delta")
    final = events[-1]["data"]
    assert streamed == final["final_text"] and streamed.startswith("Development mock model")
    assert final["proposal"]["type"] == "task_proposal"
    status = client.get(f"/v1/chat/runs/{r['run_id']}", headers=device.headers).json()["data"]
    assert status["state"] == "completed"
    assert status["assistant_message"]["status"] == "completed"
    assert status["assistant_message"]["body"] == streamed


def test_b1_11_replay_after_seq_returns_only_newer(
    client, device, factory, settings, clock
) -> None:
    r = turn(client, device, "hello there").json()["data"]
    run_worker_once(factory, settings, clock.now, "w")
    full = sse(client, device, r["run_id"])
    n = full[1]["id"]
    tail = sse(client, device, r["run_id"], after=n)
    assert [e["id"] for e in tail] == [e["id"] for e in full if e["id"] > n]
    with client.stream(
        "GET",
        f"/v1/chat/runs/{r['run_id']}/events",
        headers={**device.headers, "Last-Event-ID": str(n)},
    ) as resp:
        ids = [int(line[4:]) for line in resp.iter_lines() if line.startswith("id: ")]
    assert ids[0] == n + 1


def test_b1_12_15_crashed_generation_is_never_regenerated(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    calls = scripted(monkeypatch, lambda req: iter([TextDelta("x"), StreamFinished("end_turn")]))
    r = turn(client, device, "hello").json()["data"]
    # Simulate: a worker leased the job, marked the run running, called the provider, then died.
    with transaction(factory) as s:
        queue.lease(s, worker_id="dead-worker", now=clock.now(), lease_seconds=30)
        run = s.get(AIRun, uuid.UUID(r["run_id"]))
        run.state = "running"
        s.get(Message, uuid.UUID(r["assistant_message_id"])).body = "partial ans"
    clock.advance(timedelta(seconds=31))
    from della.jobs.runner import run_scheduler_once

    run_scheduler_once(factory, clock.now, "sched")  # reclaims the stale lease
    run_worker_once(factory, settings, clock.now, "w2")
    assert calls == []  # the provider was NOT called a second time
    st = client.get(f"/v1/chat/runs/{r['run_id']}", headers=device.headers).json()["data"]
    assert st["state"] == "interrupted" and st["error"]["code"] == "worker_restarted"
    assert st["assistant_message"]["status"] == "interrupted"
    assert st["assistant_message"]["body"] == "partial ans"
    assert st["usage"]["usage_source"] == "estimate"


def test_b1_13_midstream_error_keeps_partial_not_completed(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    def ev(req):
        yield TextDelta("The first half")
        raise ProviderError(
            "provider_unavailable", "Could not reach the AI provider.", retryable=True
        )

    scripted(monkeypatch, ev)
    r = turn(client, device, "hello").json()["data"]
    run_worker_once(factory, settings, clock.now, "w")
    events = sse(client, device, r["run_id"])
    assert events[-1]["event"] == "run_failed"
    assert events[-1]["data"]["code"] == "provider_unavailable" and events[-1]["data"]["retryable"]
    st = client.get(f"/v1/chat/runs/{r['run_id']}", headers=device.headers).json()["data"]
    assert st["state"] == "interrupted"
    assert st["assistant_message"]["status"] == "interrupted"
    assert st["assistant_message"]["body"] == "The first half"


def test_b1_14_cancel_is_idempotent_and_never_relabels_completed(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    calls = scripted(monkeypatch, lambda req: iter([TextDelta("done"), StreamFinished("end_turn")]))
    # queued -> cancelled without any provider call
    q = turn(client, device, "first").json()["data"]
    for _ in range(2):
        c = client.post(f"/v1/chat/runs/{q['run_id']}/cancel", headers=device.headers)
        assert c.status_code == 200 and c.json()["data"]["state"] == "cancelled"
    run_worker_once(factory, settings, clock.now, "w")
    assert calls == []
    # completed stays completed
    d = turn(client, device, "second").json()["data"]
    run_worker_once(factory, settings, clock.now, "w")
    c = client.post(f"/v1/chat/runs/{d['run_id']}/cancel", headers=device.headers)
    assert c.json()["data"]["state"] == "completed"


def test_b1_14b_cancel_during_stream_stops_and_marks_cancelled(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    monkeypatch.setattr(generation, "FLUSH_CHARS", 1)
    state: dict[str, Any] = {}

    def ev(req):
        yield TextDelta("partial ")
        with transaction(factory) as s:  # the owner taps Stop while tokens are arriving
            s.get(AIRun, state["run"]).state = "cancel_requested"
        yield TextDelta("never shown")
        yield StreamFinished("end_turn")

    scripted(monkeypatch, ev)
    r = turn(client, device, "go").json()["data"]
    state["run"] = uuid.UUID(r["run_id"])
    run_worker_once(factory, settings, clock.now, "w")
    st = client.get(f"/v1/chat/runs/{r['run_id']}", headers=device.headers).json()["data"]
    assert st["state"] == "cancelled" and st["assistant_message"]["status"] == "cancelled"
    assert "never shown" not in st["assistant_message"]["body"]


def test_b1_15_completed_chat_survives_restart(app, settings, clock, device, factory) -> None:
    from della.app import create_app

    with TestClient(app) as c1:
        r = turn(c1, device, "persist me").json()["data"]
    run_worker_once(factory, settings, clock.now, "w")
    app.state.engine.dispose()
    fresh = create_app(settings, clock)
    with TestClient(fresh) as c2:
        msgs = c2.get(
            f"/v1/chat/conversations/{r['conversation_id']}/messages", headers=device.headers
        ).json()["data"]
    fresh.state.engine.dispose()
    assert [(m["role"], m["status"]) for m in msgs] == [
        ("user", "completed"),
        ("assistant", "completed"),
    ]


def test_b1_16_concurrent_same_key_generates_once(client, device, factory) -> None:
    cid = uuid.uuid4()
    results: list[Any] = []
    barrier = threading.Barrier(4)

    def go() -> None:
        barrier.wait()
        results.append(turn(client, device, "race", cid=cid, key="race-key"))

    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    ok = [r for r in results if r.status_code == 202]
    assert ok and len({r.json()["data"]["run_id"] for r in ok}) == 1
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(AIRun)) == 1


# ---------------------------------------------------------------- AI configuration and spending


def test_b1_17_missing_key_is_typed_and_saves_nothing(client, device, settings, factory) -> None:
    settings.ai_provider = "anthropic"
    settings.anthropic_api_key = None
    r = turn(client, device, "hello")
    assert r.status_code == 503 and r.json()["error"]["code"] == "provider_not_configured"
    settings.anthropic_api_key = SecretStr("test-key")
    r = turn(client, device, "hello")  # key but no model for the lane
    assert r.status_code == 503 and "DELLA_MODEL_LANE_BALANCED" in r.json()["error"]["message"]
    settings.model_lane_balanced = "not-a-real-model"
    r = turn(client, device, "hello")
    assert r.status_code == 503 and "registry" in r.json()["error"]["message"]
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(Message)) == 0
        assert s.scalar(select(func.count()).select_from(AIRun)) == 0


def test_b1_19_concurrent_budget_reservations_respect_cap(
    client, factory, settings, owner_code, clock
) -> None:
    from tests.conftest import new_code, pair

    settings.ai_provider = "anthropic"
    settings.anthropic_api_key = SecretStr("test-key")
    settings.model_lane_balanced = "claude-haiku-5-5"
    settings.max_concurrent_ai_runs = 8
    settings.daily_ai_budget_usd = Decimal("0.0050")  # each reservation is ~0.003 USD
    devs = [pair(client, owner_code)] + [
        pair(client, new_code(factory, settings, clock)) for _ in range(3)
    ]
    results: list[int] = []
    barrier = threading.Barrier(len(devs))

    errors: list[BaseException] = []

    def go(d: Paired) -> None:
        barrier.wait()
        try:
            results.append(turn(client, d, "hello").status_code)
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=go, args=(d,)) for d in devs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert sorted(results) == [202, 402, 402, 402]
    with factory() as s:
        total = s.scalar(select(func.sum(AIUsageLedger.reserved_usd)))
        assert total is not None and total <= settings.daily_ai_budget_usd


def test_b1_21_usage_recorded_from_provider_or_labelled(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    scripted(
        monkeypatch,
        lambda req: iter([TextDelta("hi"), UsageUpdate(1200, 340), StreamFinished("end_turn")]),
    )
    r = turn(client, device, "a").json()["data"]
    run_worker_once(factory, settings, clock.now, "w")
    st = client.get(f"/v1/chat/runs/{r['run_id']}", headers=device.headers).json()["data"]
    assert st["usage"]["input_tokens"] == 1200 and st["usage"]["output_tokens"] == 340
    assert st["usage"]["usage_source"] == "mock"  # mock provider: zero-cost, labelled
    usage = client.get("/v1/ai/usage", headers=device.headers).json()["data"]
    assert usage["breakdown"][0]["usage_source"] == "mock"
    assert "provider invoice is authoritative" in usage["note"]

    scripted(monkeypatch, lambda req: iter([TextDelta("no usage"), StreamFinished("end_turn")]))
    r2 = turn(client, device, "b").json()["data"]
    run_worker_once(factory, settings, clock.now, "w")
    with factory() as s:
        led = s.scalar(select(AIUsageLedger).where(AIUsageLedger.run_id == uuid.UUID(r2["run_id"])))
        assert led.state == "settled" and led.usage_source == "mock"


def test_b1_22_context_truncation_and_domain_isolation(
    client, device, factory, settings, clock
) -> None:
    from della.llm.context import build
    from della.llm.registry import MOCK_MODEL_ID, lookup

    settings.max_context_chars = 2_000
    first = turn(client, device, "A" * 900).json()["data"]
    run_worker_once(factory, settings, clock.now, "w")
    for i in range(3):
        turn(client, device, f"{i}" * 900, conv=first["conversation_id"])
        run_worker_once(factory, settings, clock.now, "w")
    other = turn(client, device, "SECRET-OTHER-DOMAIN", security_domain="professional").json()[
        "data"
    ]
    run_worker_once(factory, settings, clock.now, "w")
    last = turn(client, device, "latest", conv=first["conversation_id"]).json()["data"]
    with factory() as s:
        run = s.get(AIRun, uuid.UUID(last["run_id"]))
        built = build(s, settings, run, lookup(MOCK_MODEL_ID, settings), clock.now())
    texts = " ".join(p.text for m in built.request.messages for p in m.parts if hasattr(p, "text"))
    assert built.context_limited is True
    assert "A" * 900 not in texts  # oldest turn dropped first
    assert "latest" in texts and "SECRET-OTHER-DOMAIN" not in texts
    assert other["conversation_id"] != first["conversation_id"]


def test_turns_rejected_when_too_many_active(client, device, settings) -> None:
    settings.max_concurrent_ai_runs = 1
    assert turn(client, device, "one").status_code == 202
    r = turn(client, device, "two")
    assert r.status_code == 429 and r.json()["error"]["code"] == "too_many_active_runs"


def test_conversation_list_pagination_and_archive(client, device, factory, settings, clock) -> None:
    ids = []
    for i in range(3):
        # Separate chats are created explicitly; a bare turn joins the one continuous thread.
        conv = client.post(
            "/v1/chat/conversations",
            json={"title": f"conv {i}"},
            headers={**device.headers, "Idempotency-Key": str(uuid.uuid4())},
        ).json()["data"]["id"]
        ids.append(turn(client, device, f"conv {i}", conv=conv).json()["data"]["conversation_id"])
        run_worker_once(factory, settings, clock.now, "w")
        clock.advance(timedelta(seconds=1))
    page = client.get("/v1/chat/conversations?limit=2", headers=device.headers).json()
    assert [c["id"] for c in page["data"]] == ids[::-1][:2] and page["meta"]["next_cursor"]
    rest = client.get(
        f"/v1/chat/conversations?limit=2&cursor={page['meta']['next_cursor']}",
        headers=device.headers,
    ).json()
    assert [c["id"] for c in rest["data"]] == [ids[0]]
    a = client.patch(
        f"/v1/chat/conversations/{ids[0]}", json={"archived": True}, headers=device.headers
    )
    assert a.status_code == 200 and a.json()["data"]["archived"]
    listed = [
        c["id"] for c in client.get("/v1/chat/conversations", headers=device.headers).json()["data"]
    ]
    assert ids[0] not in listed
    r = turn(client, device, "x", conv=ids[0])
    assert r.status_code == 409


def test_model_proposal_from_provider_is_validated(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    scripted(
        monkeypatch,
        lambda req: iter(
            [
                TextDelta("I can track that."),
                ProposalCandidate(
                    {
                        "type": "task",
                        "title": "Pay rent",
                        "due_kind": "date",
                        "due_value": "2027-02-01",
                        "timezone": "America/Los_Angeles",
                        "priority": 3,
                        "confidence": "high",
                    }
                ),
                StreamFinished("tool_use"),
            ]
        ),
    )
    r = turn(client, device, "remind me to pay rent feb 1").json()["data"]
    run_worker_once(factory, settings, clock.now, "w")
    st = client.get(f"/v1/chat/runs/{r['run_id']}", headers=device.headers).json()["data"]
    p = st["assistant_message"]["proposal"]
    assert p["type"] == "task_proposal" and p["due"] == {
        "kind": "date",
        "at": None,
        "on": "2027-02-01",
        "timezone": "America/Los_Angeles",
    }
    conf = client.post(
        f"/v1/chat/proposals/{r['assistant_message_id']}/confirm", headers=device.headers
    )
    assert conf.status_code == 200 and conf.json()["data"]["task"]["title"] == "Pay rent"


def test_ambiguous_or_low_confidence_proposals_are_dropped(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    scripted(
        monkeypatch,
        lambda req: iter(
            [
                TextDelta("When exactly?"),
                ProposalCandidate(
                    {
                        "type": "task",
                        "title": "Call",
                        "due_kind": "datetime",
                        "due_value": "2027-02-01T09:00:00",
                        "timezone": "America/Los_Angeles",
                        "priority": 2,
                        "confidence": "high",
                    }
                ),  # no offset: ambiguous
                StreamFinished("end_turn"),
            ]
        ),
    )
    r = turn(client, device, "remind me").json()["data"]
    run_worker_once(factory, settings, clock.now, "w")
    with factory() as s:
        types = [
            e.type
            for e in s.scalars(
                select(AIRunEvent)
                .where(AIRunEvent.run_id == uuid.UUID(r["run_id"]))
                .order_by(AIRunEvent.seq)
            )
        ]
    assert "proposal_rejected" in types
    st = client.get(f"/v1/chat/runs/{r['run_id']}", headers=device.headers).json()["data"]
    assert st["assistant_message"]["proposal"] is None


def test_generation_handler_extends_lease(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    monkeypatch.setattr(generation, "FLUSH_CHARS", 1)
    seen: list[Any] = []

    def ev(req):
        for i in range(3):
            yield TextDelta(f"{i}")
            with factory() as s:
                from della.models import Job

                seen.append(s.scalar(select(Job.lease_expires_at).where(Job.kind == "ai.generate")))
            clock.advance(timedelta(seconds=10))
        yield StreamFinished("end_turn")

    scripted(monkeypatch, ev)
    turn(client, device, "x")
    run_worker_once(factory, settings, clock.now, "w")
    assert seen[-1] > seen[0]


def _unused(ctx: JobContext) -> None:  # keep import used for type clarity
    del ctx
