"""Prompt 1 tests 14, 15 and 18."""

from datetime import timedelta

from alembic import command
from sqlalchemy import create_engine, inspect

from della.jobs.runner import run_scheduler_once, run_worker_once
from della.migrations_info import alembic_config
from tests.conftest import MONITOR


def test_live_and_ready(client) -> None:
    assert client.get("/health/live").json()["status"] == "ok"
    r = client.get("/health/ready")
    assert r.status_code == 200 and r.json()["checks"] == {"database": "ok", "migrations": "ok"}


def test_worker_health_requires_auth(client) -> None:
    assert client.get("/health/worker").status_code == 401
    assert client.get("/health/worker", headers={"X-Monitor-Token": "wrong"}).status_code == 401


def test_live_while_scheduler_stalled(client, factory, settings, clock) -> None:
    h = {"X-Monitor-Token": MONITOR}
    r = client.get("/health/worker", headers=h)
    assert r.status_code == 503 and r.json()["components"]["scheduler"]["status"] == "never_seen"
    run_scheduler_once(factory, clock.now, "s")
    run_worker_once(factory, settings, clock.now, "w", queue_name="default")
    run_worker_once(factory, settings, clock.now, "a", queue_name="ai")
    assert client.get("/health/worker", headers=h).status_code == 200
    # Scheduler stops ticking; the worker keeps going; HTTP stays live.
    clock.advance(timedelta(seconds=settings.heartbeat_stale_seconds + 5))
    run_worker_once(factory, settings, clock.now, "w", queue_name="default")
    run_worker_once(factory, settings, clock.now, "a", queue_name="ai")
    assert client.get("/health/live").status_code == 200
    r = client.get("/health/worker", headers=h)
    assert r.status_code == 503
    body = r.json()
    assert body["components"]["scheduler"]["status"] == "stalled"
    assert body["components"]["worker"]["status"] == "ok"
    assert body["components"]["ai-worker"]["status"] == "ok"


def test_owner_can_read_worker_health(client, device) -> None:
    r = client.get("/health/worker", headers=device.headers)
    assert r.status_code in (200, 503) and "components" in r.json()


def test_integrations_are_honest(client, device) -> None:
    data = client.get("/v1/integrations", headers=device.headers).json()["data"]
    assert data and all(i["connected"] is False for i in data)
    assert all(i["status"] == "not_configured" for i in data)
    n = client.get("/v1/notifications/status", headers=device.headers).json()["data"]
    assert n["server_push"] == "not_configured" and n["delivery_sink"] == "none"


def test_enabled_flag_without_connector_is_not_connected(client, device, settings) -> None:
    settings.google_enabled = True
    data = client.get("/v1/integrations", headers=device.headers).json()["data"]
    # Flag-only providers stay "configured_unverified"; Google Calendar is a real connector and
    # reports not_configured until an OAuth client exists. Neither may claim to be connected.
    gmail = next(i for i in data if i["provider"] == "gmail")
    assert gmail["status"] == "configured_unverified" and gmail["connected"] is False
    cal = next(i for i in data if i["provider"] == "google_calendar")
    assert cal["status"] == "not_configured" and cal["connected"] is False


def test_migrations_apply_to_fresh_database(migrated_db) -> None:
    from sqlalchemy.engine import make_url

    url = make_url(migrated_db).set(database="della_test_fresh")
    admin = create_engine(
        make_url(migrated_db).set(database="postgres"), isolation_level="AUTOCOMMIT"
    )
    with admin.connect() as c:
        c.exec_driver_sql('DROP DATABASE IF EXISTS "della_test_fresh" WITH (FORCE)')
        c.exec_driver_sql('CREATE DATABASE "della_test_fresh"')
    try:
        rendered = url.render_as_string(hide_password=False)
        cfg = alembic_config(rendered)
        command.upgrade(cfg, "head")
        eng = create_engine(rendered)
        tables = set(inspect(eng).get_table_names())
        eng.dispose()
        assert {
            "users",
            "devices",
            "sessions",
            "tasks",
            "task_events",
            "messages",
            "jobs",
            "audit_logs",
            "security_domains",
            "ingestion_events",
            "artifacts",
            "memories",
            "entities",
            "reminder_instances",
        } <= tables
        command.downgrade(cfg, "base")
    finally:
        with admin.connect() as c:
            c.exec_driver_sql('DROP DATABASE IF EXISTS "della_test_fresh" WITH (FORCE)')
        admin.dispose()


def test_audit_tables_are_append_only(factory) -> None:
    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from della.audit import log as audit
    from della.db import transaction
    from tests.conftest import START

    with transaction(factory) as s:
        audit.record(s, now=START, action="x", result_code="ok", owner_id=None, actor_kind="system")
    with pytest.raises(DBAPIError), transaction(factory) as s:
        s.execute(text("UPDATE audit_logs SET result_code = 'tampered'"))


def test_gate_f_cost_alarm_levels(client, device, factory, settings, clock) -> None:
    from decimal import Decimal

    from sqlalchemy import select

    from della.models import AIUsageLedger, User
    from tests.conftest import MONITOR

    h = {"X-Monitor-Token": MONITOR}
    assert client.get("/health/worker", headers=h).json()["ai_cost"]["status"] == "ok"
    with factory.begin() as s:
        owner = s.scalar(select(User.id))
        s.add(
            AIUsageLedger(
                owner_id=owner,
                provider="anthropic",
                model_id="m",
                kind="chat",
                state="settled",
                usage_source="provider_final",
                pricing_version="test",
                reserved_usd=Decimal("15"),
                actual_usd=Decimal("15"),
                billing_month=clock.now().strftime("%Y-%m"),
                billing_day=clock.now().date(),
                created_at=clock.now(),
                updated_at=clock.now(),
            )
        )
    cost = client.get("/health/worker", headers=h).json()["ai_cost"]
    assert cost["status"] == "warning" and cost["cap_usd"] == "18.00"
