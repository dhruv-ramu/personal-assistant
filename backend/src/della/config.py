"""Typed, validated configuration. All settings come from DELLA_* environment variables."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET_PLACEHOLDER = "dev-only-insecure-secret-change-me-0000000000"  # noqa: S105


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DELLA_", env_file=None, extra="ignore")

    env: Literal["development", "test", "production"] = "development"
    database_url: SecretStr = SecretStr("postgresql+psycopg://della:change-me@localhost:5432/della")
    public_base_url: str = "http://localhost:8000"
    log_level: str = "INFO"
    bootstrap_allowed: bool = True
    secret_key: SecretStr = SecretStr(DEV_SECRET_PLACEHOLDER)
    monitor_token: SecretStr | None = None
    cors_origins: list[str] = Field(default_factory=list)

    ai_provider: Literal["mock"] = "mock"
    daily_ai_budget_usd: float = 0.60
    monthly_ai_budget_usd: float = 18.00

    apns_enabled: bool = False
    google_enabled: bool = False
    canvas_enabled: bool = False
    slack_enabled: bool = False

    default_timezone: str = "America/Los_Angeles"
    # Reminder time used for date-only deadlines; the due date itself is never changed.
    date_only_reminder_time: str = "09:00"

    access_token_ttl_seconds: int = 900
    refresh_token_ttl_seconds: int = 30 * 24 * 3600
    pairing_code_ttl_seconds: int = Field(default=600, le=600)
    pairing_max_failures_per_window: int = 5
    pairing_failure_window_seconds: int = 900

    job_lease_seconds: int = 60
    job_max_attempts: int = 5
    worker_poll_seconds: float = 2.0
    scheduler_tick_seconds: float = 15.0
    heartbeat_stale_seconds: int = 90

    @field_validator("default_timezone")
    @classmethod
    def _valid_tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown IANA timezone: {v}") from exc
        return v

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if self.env != "production":
            return self
        problems: list[str] = []
        if self.bootstrap_allowed:
            problems.append("DELLA_BOOTSTRAP_ALLOWED must be false in production")
        if urlparse(self.public_base_url).scheme != "https":
            problems.append("DELLA_PUBLIC_BASE_URL must be https in production")
        if "change-me" in self.database_url.get_secret_value():
            problems.append("DELLA_DATABASE_URL uses the example password")
        key = self.secret_key.get_secret_value()
        if key == DEV_SECRET_PLACEHOLDER or len(key) < 32:
            problems.append("DELLA_SECRET_KEY must be set to >=32 random characters")
        if self.monitor_token is None or len(self.monitor_token.get_secret_value()) < 24:
            problems.append("DELLA_MONITOR_TOKEN must be set to >=24 random characters")
        if "*" in self.cors_origins:
            problems.append("wildcard CORS is not allowed in production")
        if problems:
            raise ValueError("; ".join(problems))
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
