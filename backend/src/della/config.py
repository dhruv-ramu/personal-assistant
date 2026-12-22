"""Typed, validated configuration. All settings come from DELLA_* environment variables."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET_PLACEHOLDER = "dev-only-insecure-secret-change-me-0000000000"  # noqa: S105


class Settings(BaseSettings):
    # Blank values (e.g. `KEY=` in .env or `${KEY:-}` in Compose) mean "not set", not "".
    model_config = SettingsConfigDict(
        env_prefix="DELLA_", env_file=None, extra="ignore", env_ignore_empty=True
    )

    env: Literal["development", "test", "production"] = "development"
    database_url: SecretStr = SecretStr("postgresql+psycopg://della:change-me@localhost:5432/della")
    public_base_url: str = "http://localhost:8000"
    log_level: str = "INFO"
    bootstrap_allowed: bool = True
    secret_key: SecretStr = SecretStr(DEV_SECRET_PLACEHOLDER)
    monitor_token: SecretStr | None = None
    cors_origins: list[str] = Field(default_factory=list)

    # ---- AI chat (Gate B1). Model IDs have no defaults: an unset lane is "not configured".
    ai_provider: Literal["mock", "anthropic", "disabled"] = "mock"
    anthropic_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("ANTHROPIC_API_KEY", "DELLA_ANTHROPIC_API_KEY")
    )
    model_lane_fast: str | None = None
    model_lane_balanced: str | None = None
    model_lane_deep: str | None = None
    # Optional per-request effort (`low`..`max`) sent to models that support it; unset = omit.
    chat_effort: str | None = None
    max_chat_output_tokens: int = Field(default=2048, ge=64, le=64000)
    max_concurrent_ai_runs: int = Field(default=1, ge=1, le=8)
    max_context_chars: int = Field(default=60_000, ge=2_000)
    max_history_messages: int = Field(default=30, ge=2)
    turns_per_minute: int = Field(default=12, ge=1)
    daily_ai_budget_usd: Decimal = Decimal("0.60")
    monthly_ai_budget_usd: Decimal = Decimal("18.00")
    # JSON overrides, e.g. {"my-model": {"input": "1.00", "output": "5.00", "vision": true}}
    model_registry_overrides: str | None = None

    transcription_provider: Literal["disabled", "openai", "mock"] = "disabled"
    openai_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("OPENAI_API_KEY", "DELLA_OPENAI_API_KEY")
    )
    transcription_model_id: str | None = None
    # No default price: transcription stays disabled until a verified price is configured.
    transcription_usd_per_minute: Decimal | None = None

    # ---- Files
    blob_dir: str = "/var/lib/della/blobs"
    storage_quota_mb: int = Field(default=2048, ge=1)
    max_image_mb: int = 10
    max_audio_mb: int = 25
    max_audio_seconds: int = 15 * 60
    max_pdf_mb: int = 20
    max_pdf_pages: int = 200
    max_text_mb: int = 2
    max_attachments_per_turn: int = 4

    # ---- Reminders and notifications (Gate B2). Local iPhone notifications need no paid
    # Apple account. APNs is not implemented in this build: enabling it reports not_configured.
    notifications_local_enabled: bool = True
    apns_enabled: bool = False
    # Test/dev-only internal sink that records "accepted_by_mock_sink"; never a device alert.
    notification_sink: Literal["none", "mock"] = "none"
    reminder_schedule_horizon_days: int = Field(default=21, ge=1, le=60)
    reminder_max_local_pending: int = Field(default=48, ge=1, le=64)
    reminder_high_priority_reserve: int = Field(default=8, ge=0, le=32)
    reminder_max_per_task_per_day: int = Field(default=6, ge=1, le=24)
    reminder_max_per_owner_per_day: int = Field(default=40, ge=1, le=200)
    reminder_max_snooze_minutes: int = Field(default=24 * 60, ge=5, le=7 * 24 * 60)
    reminder_max_snoozes: int = Field(default=12, ge=1, le=100)
    # A device that hasn't confirmed its local schedule for this long is reported as stale.
    device_sync_stale_seconds: int = Field(default=24 * 3600, ge=300)
    # Ready jobs older than this make the reminder service "degraded".
    reminder_queue_lag_seconds: int = Field(default=120, ge=15)
    google_enabled: bool = False
    # Gate D: Google Calendar (read-only). Create an OAuth client in your own Google Cloud project;
    # until client id + secret are set the connector reports `not_configured`.
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    # Must exactly match an authorized redirect URI on the Google OAuth client.
    google_redirect_uri: str | None = None
    # Where the browser goes after the callback (the app's URL scheme).
    google_app_return_url: str = "della://integrations/done"
    calendar_sync_minutes: int = Field(default=15, ge=5, le=240)
    canvas_enabled: bool = False
    slack_enabled: bool = False

    default_timezone: str = "America/Los_Angeles"
    # Reminder time used for date-only deadlines; the due date itself is never changed.
    date_only_reminder_time: str = "09:00"

    access_token_ttl_seconds: int = 900
    refresh_token_ttl_seconds: int = 30 * 24 * 3600
    # A refresh whose response was lost can be retried once with the old token within this window.
    refresh_grace_seconds: int = Field(default=30, ge=0, le=120)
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
        if self.notification_sink == "mock":
            problems.append("DELLA_NOTIFICATION_SINK=mock is test-only (it is not a delivery)")
        if self.apns_enabled:
            problems.append("DELLA_APNS_ENABLED: no APNs adapter exists in this build")
        if self.ai_provider == "mock":
            problems.append("DELLA_AI_PROVIDER=mock is not allowed in production")
        if problems:
            raise ValueError("; ".join(problems))
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
