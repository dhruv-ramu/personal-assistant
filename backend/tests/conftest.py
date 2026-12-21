"""Test harness: an isolated, freshly migrated Postgres database (never a production URL)."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from della.app import create_app
from della.auth.pairing import bootstrap_owner, create_pairing_code
from della.config import Settings
from della.core.clock import FrozenClock
from della.db import make_engine, make_session_factory, transaction
from della.migrations_info import alembic_config

TEST_DB_URL = os.environ.get(
    "DELLA_TEST_DATABASE_URL",
    "postgresql+psycopg://della:change-me@127.0.0.1:5433/della_test",
)
_url = make_url(TEST_DB_URL)
if not (_url.database or "").endswith("_test"):
    raise RuntimeError("Refusing to run tests against a database whose name does not end in _test")
if _url.host not in ("127.0.0.1", "localhost", "db"):
    raise RuntimeError("Refusing to run tests against a non-local database host")

START = datetime(2027, 1, 5, 17, 0, tzinfo=UTC)  # Tue 5 Jan 2027, 09:00 in Los Angeles
SECRET = "test-secret-key-0123456789abcdef0123456789"
MONITOR = "monitor-token-for-tests-000000"


@pytest.fixture(autouse=True)
def _no_external_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """B1-34: tests can never reach a real (paid) provider. Only loopback DB traffic is allowed."""
    import socket

    real = socket.create_connection

    def guarded(address: Any, *args: Any, **kwargs: Any) -> Any:
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise RuntimeError(f"external network access blocked in tests: {host}")
        return real(address, *args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", guarded)


def _recreate_database() -> None:
    admin = create_engine(_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{_url.database}" WITH (FORCE)'))
        c.execute(text(f'CREATE DATABASE "{_url.database}"'))
    admin.dispose()


@pytest.fixture(scope="session")
def migrated_db() -> str:
    _recreate_database()
    command.upgrade(alembic_config(TEST_DB_URL), "head")
    return TEST_DB_URL


@pytest.fixture(scope="session")
def engine(migrated_db: str) -> Iterator[Any]:
    eng = make_engine(migrated_db)
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def _clean(request: pytest.FixtureRequest) -> Iterator[None]:
    yield
    if "engine" in request.fixturenames:
        eng = request.getfixturevalue("engine")
        with eng.begin() as c:
            tables = [
                r[0]
                for r in c.execute(
                    text(
                        "SELECT tablename FROM pg_tables WHERE schemaname='public' "
                        "AND tablename <> 'alembic_version'"
                    )
                )
            ]
            c.execute(text("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " CASCADE"))


@pytest.fixture
def settings(migrated_db: str, tmp_path: Any) -> Settings:
    return Settings(
        env="test",
        database_url=SecretStr(migrated_db),
        secret_key=SecretStr(SECRET),
        monitor_token=SecretStr(MONITOR),
        log_level="WARNING",
        default_timezone="America/Los_Angeles",
        ai_provider="mock",
        transcription_provider="disabled",
        blob_dir=str(tmp_path / "blobs"),
        anthropic_api_key=None,
        openai_api_key=None,
    )


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock(START)


@pytest.fixture
def factory(engine: Any) -> sessionmaker[Session]:
    return make_session_factory(engine)


@pytest.fixture
def app(settings: Settings, clock: FrozenClock, engine: Any) -> Any:
    return create_app(settings, clock)


@pytest.fixture
def client(app: Any) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c
    app.state.engine.dispose()


@pytest.fixture
def owner_code(factory: sessionmaker[Session], settings: Settings, clock: FrozenClock) -> str:
    with transaction(factory) as s:
        bootstrap_owner(
            s, settings, clock.now(), display_name="Test Owner", timezone="America/Los_Angeles"
        )
        return create_pairing_code(s, settings, clock.now()).code


def new_code(factory: sessionmaker[Session], settings: Settings, clock: FrozenClock) -> str:
    with transaction(factory) as s:
        return create_pairing_code(s, settings, clock.now()).code


@dataclass
class Paired:
    access: str
    refresh: str
    device_id: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access}"}


def pair(client: TestClient, code: str, name: str = "Test iPhone") -> Paired:
    r = client.post("/v1/auth/pair/start", json={"platform": "test", "device_name": name})
    assert r.status_code == 200, r.text
    ch = r.json()["data"]["challenge_id"]
    r = client.post("/v1/auth/pair/complete", json={"challenge_id": ch, "code": code})
    assert r.status_code == 201, r.text
    d = r.json()["data"]
    return Paired(d["access_token"], d["refresh_token"], d["device_id"])


@pytest.fixture
def device(client: TestClient, owner_code: str) -> Paired:
    return pair(client, owner_code)


def idem() -> dict[str, str]:
    return {"Idempotency-Key": f"test:{uuid.uuid4()}"}


def create_task(client: TestClient, dev: Paired, **body: Any) -> dict[str, Any]:
    body.setdefault("title", "Finish draft")
    r = client.post("/v1/tasks", json=body, headers={**dev.headers, **idem()})
    assert r.status_code == 201, r.text
    return r.json()["data"]
