"""Prompt 1 test 17: logs, audit rows and errors never contain tokens, codes or private text."""

import json
import logging
import uuid

from sqlalchemy import select

from della.jobs.runner import run_worker_once
from della.logs import JsonFormatter
from della.models import AuditLog, PairingCode
from tests.conftest import create_task, pair


def test_no_secrets_in_logs_or_audit(client, owner_code, factory, settings, clock, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    dev = pair(client, owner_code)
    refreshed = client.post("/v1/auth/refresh", json={"refresh_token": dev.refresh}).json()["data"]
    headers = {"Authorization": f"Bearer {refreshed['access_token']}"}
    private = "PRIVATE-medical-appointment-note"
    client.post(
        "/v1/chat/messages",
        headers=headers,
        json={"client_message_id": str(uuid.uuid4()), "body": private},
    )
    create_task(client, type("D", (), {"headers": headers})(), title=private)
    run_worker_once(factory, settings, clock.now, "w")
    logging.getLogger("della.test").info("token leak attempt %s", refreshed["refresh_token"])

    formatter = JsonFormatter()
    rendered = "\n".join(formatter.format(r) for r in caplog.records)
    with factory() as s:
        audit_dump = json.dumps([a.metadata_redacted for a in s.scalars(select(AuditLog))])
        stored_hashes = [p.code_hash for p in s.scalars(select(PairingCode))]
    for secret in (
        owner_code,
        dev.access,
        dev.refresh,
        refreshed["access_token"],
        refreshed["refresh_token"],
        private,
    ):
        assert secret not in rendered
        assert secret not in audit_dump
    assert owner_code not in stored_hashes  # only HMACs are stored


def test_validation_errors_do_not_echo_input(client, device) -> None:
    secret = "do-not-echo-" + "x" * 2000
    r = client.post(
        "/v1/tasks",
        json={"title": secret * 1, "priority": 99},
        headers={**device.headers, "Idempotency-Key": "k1"},
    )
    assert r.status_code == 422
    assert secret not in r.text
