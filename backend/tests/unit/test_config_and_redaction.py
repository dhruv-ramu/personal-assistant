"""Production guards (I) and redaction (T17)."""

import pytest
from pydantic import SecretStr, ValidationError

from della.audit.redaction import REDACTED, redact, redact_text
from della.config import Settings


def test_production_rejects_dev_defaults() -> None:
    with pytest.raises(ValidationError) as e:
        Settings(env="production")
    msg = str(e.value)
    for needle in ("BOOTSTRAP", "https", "example password", "SECRET_KEY", "MONITOR_TOKEN"):
        assert needle in msg


def test_production_accepts_hardened_config() -> None:
    s = Settings(
        env="production",
        bootstrap_allowed=False,
        public_base_url="https://della.example.test",
        database_url=SecretStr("postgresql+psycopg://della:Zx9-long-random@db/della"),
        secret_key=SecretStr("x" * 48),
        monitor_token=SecretStr("m" * 32),
    )
    assert s.env == "production"


def test_production_rejects_wildcard_cors() -> None:
    with pytest.raises(ValidationError):
        Settings(
            env="production",
            bootstrap_allowed=False,
            public_base_url="https://a.test",
            database_url=SecretStr("postgresql+psycopg://u:strong@db/d"),
            secret_key=SecretStr("x" * 48),
            monitor_token=SecretStr("m" * 32),
            cors_origins=["*"],
        )


def test_redaction() -> None:
    tok = "drt_" + "A" * 43
    assert tok not in redact_text(f"refresh {tok}")
    assert "Bearer [redacted]" in redact_text("Authorization: Bearer dat_abcdefghijklmnopqrstuvwx")
    out = redact(
        {
            "refresh_token": "x",
            "body": "private",
            "title": "secret plan",
            "count": 3,
            "result_code": "ok",
        }
    )
    assert out == {
        "refresh_token": REDACTED,
        "body": REDACTED,
        "title": REDACTED,
        "count": 3,
        "result_code": "ok",
    }
