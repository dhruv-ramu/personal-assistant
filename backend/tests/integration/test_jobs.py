"""Prompt 1 tests 10-11 and D2: leasing, reclaim, bounded retry, dead letters, crash recovery."""

import threading
import uuid
from datetime import timedelta

from sqlalchemy import select

from della.db import transaction
from della.jobs import queue
from della.jobs.handlers import TerminalError
from della.jobs.runner import run_scheduler_once, run_worker_once
from della.models import DeadLetter, Job, NotificationAttempt, ReminderInstance
from tests.conftest import create_task


def _enqueue(factory, clock, n=1, kind="test.noop", max_attempts=3):
    with transaction(factory) as s:
        return [
            queue.enqueue(
                s,
                kind=kind,
                payload={"i": i},
                run_at=clock.now(),
                idempotency_key=f"k-{uuid.uuid4()}",
                now=clock.now(),
                max_attempts=max_attempts,
            ).id
            for i in range(n)
        ]


def test_duplicate_enqueue_is_ignored(factory, clock) -> None:
    with transaction(factory) as s:
        a = queue.enqueue(
            s, kind="x", payload={}, run_at=clock.now(), idempotency_key="same", now=clock.now()
        )
        b = queue.enqueue(
            s, kind="x", payload={}, run_at=clock.now(), idempotency_key="same", now=clock.now()
        )
        assert a.id == b.id
        assert queue.counts(s)["pending"] == 1


def test_two_workers_never_lease_the_same_job(factory, clock) -> None:
    ids = set(_enqueue(factory, clock, n=40))
    results: dict[str, list] = {"a": [], "b": []}
    barrier = threading.Barrier(2)

    def worker(name: str) -> None:
        barrier.wait()
        while True:
            with transaction(factory) as s:
                got = queue.lease(s, worker_id=name, now=clock.now(), lease_seconds=60, limit=3)
            if not got:
                return
            results[name].extend(j.id for j in got)

    threads = [threading.Thread(target=worker, args=(n,)) for n in results]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    a, b = set(results["a"]), set(results["b"])
    assert not (a & b)
    assert a | b == ids
    assert len(results["a"]) + len(results["b"]) == 40


def test_lease_is_fenced(factory, clock) -> None:
    (jid,) = _enqueue(factory, clock)
    with transaction(factory) as s:
        queue.lease(s, worker_id="w1", now=clock.now(), lease_seconds=30)
    clock.advance(timedelta(seconds=31))
    with transaction(factory) as s:
        assert queue.reclaim_expired(s, clock.now()) == {"retry": 1, "dead": 0}
    with transaction(factory) as s:
        queue.lease(s, worker_id="w2", now=clock.now(), lease_seconds=30)
    with transaction(factory) as s:
        assert queue.succeed(s, jid, "w1", clock.now()) is False  # stale worker can't finish
        assert queue.succeed(s, jid, "w2", clock.now()) is True


def test_crash_reclaim_then_dead_letter_after_max_attempts(factory, clock) -> None:
    (jid,) = _enqueue(factory, clock, max_attempts=2)
    for _ in range(2):
        with transaction(factory) as s:
            assert len(queue.lease(s, worker_id="crashy", now=clock.now(), lease_seconds=10)) == 1
        clock.advance(timedelta(seconds=11))  # worker "crashed": lease never finished
        with transaction(factory) as s:
            queue.reclaim_expired(s, clock.now())
    with factory() as s:
        job = s.get(Job, jid)
        assert job.state == "dead" and job.attempts == 2
        dl = s.scalar(select(DeadLetter).where(DeadLetter.original_job_id == jid))
        assert dl is not None and dl.error_class == "LeaseExpired"


def test_retry_backoff_is_bounded(factory, settings, clock) -> None:
    (jid,) = _enqueue(factory, clock, kind="test.flaky", max_attempts=3)
    calls = []

    def flaky(ctx, payload):
        calls.append(1)
        raise RuntimeError("upstream 503")

    for _ in range(10):
        run_worker_once(factory, settings, clock.now, "w", handlers={"test.flaky": flaky})
        clock.advance(timedelta(hours=2))
    assert len(calls) == 3
    with factory() as s:
        assert s.get(Job, jid).state == "dead"


def test_terminal_error_dead_letters_immediately(factory, settings, clock) -> None:
    (jid,) = _enqueue(factory, clock, kind="test.bad", max_attempts=5)

    def bad(ctx, payload):
        raise TerminalError("malformed")

    run_worker_once(factory, settings, clock.now, "w", handlers={"test.bad": bad})
    with factory() as s:
        job = s.get(Job, jid)
        assert job.state == "dead" and job.attempts == 1


def test_backoff_grows_and_caps() -> None:
    jid = uuid.uuid4()
    values = [queue.backoff_seconds(jid, n) for n in range(1, 15)]
    assert values[0] >= 10 and values[1] > values[0]
    assert max(values) <= 3600 * 1.25


def test_due_reminder_reaches_mock_sink_after_restart(
    client, device, factory, settings, clock
) -> None:
    t = create_task(
        client,
        device,
        due={
            "kind": "datetime",
            "at": "2027-01-05T09:05:00-08:00",
            "timezone": "America/Los_Angeles",
        },
        reminder_policy="at_deadline",
    )
    # The internal mock sink is opt-in (test/dev only) and is never a device notification.
    settings = settings.model_copy(update={"notification_sink": "mock"})
    # Not yet due: nothing happens.
    assert run_worker_once(factory, settings, clock.now, "w1") == 0
    # "Restart": brand-new worker identity and scheduler, job state comes only from the DB.
    clock.advance(timedelta(minutes=6))
    run_scheduler_once(factory, clock.now, "sched-2")
    assert run_worker_once(factory, settings, clock.now, "w2") == 1
    with factory() as s:
        inst = s.scalar(select(ReminderInstance).where(ReminderInstance.task_id == t["id"]))
        assert inst.state == "fired"
        att = s.scalars(select(NotificationAttempt)).all()
        assert [(a.channel, a.state) for a in att] == [("mock_sink", "accepted_by_mock_sink")]


def test_leased_reminder_for_completed_task_is_obsolete(
    client, device, factory, settings, clock
) -> None:
    t = create_task(
        client,
        device,
        due={
            "kind": "datetime",
            "at": "2027-01-05T09:05:00-08:00",
            "timezone": "America/Los_Angeles",
        },
        reminder_policy="at_deadline",
    )
    clock.advance(timedelta(minutes=6))
    with transaction(factory) as s:
        leased = queue.lease(s, worker_id="w", now=clock.now(), lease_seconds=60)
    # Task completed while the job is in flight.
    client.post(f"/v1/tasks/{t['id']}/complete", headers={**device.headers, "If-Match": "1"})
    from della.jobs.handlers import JobContext, reminder_fire

    reminder_fire(JobContext(factory, settings, clock.now), leased[0].payload)
    with factory() as s:
        assert s.scalars(select(NotificationAttempt)).all() == []
