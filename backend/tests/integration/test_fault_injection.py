"""Fault injection (backlog B13): a simulated process kill at each dangerous point.

`Killed` derives from BaseException, so it escapes the worker's error handling exactly like a
SIGKILL would: the lease is left behind and only the scheduler's reclaim can recover the job.
Invariant under test: the paid provider call happens at most once per run, a reply is never
`completed` unless its final write committed, and rule-written posts appear exactly once.
"""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from della.domain import chat as chat_domain
from della.jobs.runner import run_scheduler_once, run_worker_once
from della.llm import generation
from della.llm.chat import StreamFinished, TextDelta
from della.models import AIRun, Message, ProactivePost
from tests.integration.test_b1_chat import scripted, turn


class Killed(BaseException):
    """Stands in for the process dying (not an error the worker can catch and record)."""


def kill_once(monkeypatch, module, name):
    real = getattr(module, name)
    state = {"armed": True}

    def wrapper(*a, **kw):
        if state["armed"]:
            state["armed"] = False
            raise Killed(name)
        return real(*a, **kw)

    monkeypatch.setattr(module, name, wrapper)


def recover(factory, settings, clock) -> None:
    clock.advance(timedelta(seconds=settings.job_lease_seconds + 5))
    run_scheduler_once(factory, clock.now, "sched")  # reclaims the dead worker's lease
    run_worker_once(factory, settings, clock.now, "w2", queue_name="ai")


def run_state(factory, run_id: str) -> tuple[str, str, str]:
    with factory() as s:
        run = s.get(AIRun, uuid.UUID(run_id))
        msg = s.get(Message, run.assistant_message_id)
        return run.state, msg.status, msg.body


def test_kill_after_lease_before_provider_call_retries_once(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    calls = scripted(monkeypatch, lambda req: iter([TextDelta("hi"), StreamFinished("end_turn")]))
    kill_once(monkeypatch, generation, "build")  # dies while building context: nothing sent yet
    r = turn(client, device, "hello").json()["data"]
    with pytest.raises(Killed):
        run_worker_once(factory, settings, clock.now, "w1", queue_name="ai")
    assert calls == [] and run_state(factory, r["run_id"])[0] == "queued"  # rolled back cleanly
    recover(factory, settings, clock)
    assert calls == [1]  # safe to retry: the provider had never been called
    assert run_state(factory, r["run_id"]) == ("completed", "completed", "hi")


def test_kill_mid_stream_never_calls_provider_again(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    def events(req):
        yield TextDelta("partial answer")
        raise Killed("mid-stream")

    calls = scripted(monkeypatch, events)
    r = turn(client, device, "hello").json()["data"]
    with pytest.raises(Killed):
        run_worker_once(factory, settings, clock.now, "w1", queue_name="ai")
    recover(factory, settings, clock)
    assert calls == [1]  # unknown outcome (may be billed): never regenerated
    state, status, _ = run_state(factory, r["run_id"])
    assert state == "interrupted" and status in ("interrupted", "failed")


def test_kill_after_provider_finished_before_final_write(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    calls = scripted(
        monkeypatch, lambda req: iter([TextDelta("full answer"), StreamFinished("end_turn")])
    )
    kill_once(monkeypatch, generation, "_complete")  # provider done; completion not committed
    r = turn(client, device, "hello").json()["data"]
    with pytest.raises(Killed):
        run_worker_once(factory, settings, clock.now, "w1", queue_name="ai")
    recover(factory, settings, clock)
    assert calls == [1]
    state, status, _ = run_state(factory, r["run_id"])
    # Never "completed" without the final write; the owner sees it as interrupted with Retry.
    assert state == "interrupted" and status != "completed"


def test_kill_while_posting_proactive_message_posts_exactly_once(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    kill_once(monkeypatch, chat_domain, "post_assistant_message")
    with pytest.raises(Killed):
        run_scheduler_once(factory, clock.now, "s1", settings)
    with factory() as s:  # the post marker rolled back with the message
        assert s.scalar(select(func.count()).select_from(ProactivePost)) == 0
    run_scheduler_once(factory, clock.now, "s2", settings)
    run_scheduler_once(factory, clock.now, "s3", settings)
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(ProactivePost)) == 1
        assert (
            s.scalar(select(func.count()).select_from(Message).where(Message.role == "assistant"))
            == 1
        )
