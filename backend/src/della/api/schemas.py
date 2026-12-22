"""Request DTOs. Responses are plain dicts built by the domain serializers."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from della.core.errors import ValidationFailed
from della.domain.dates import NO_DUE, Due, make_date_due, make_datetime_due


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


MIN_YEAR, MAX_YEAR = 2000, 2100


class DueIn(_In):
    # `date_only` is accepted as an alias of `date` (Prompt 3 vocabulary); responses use `date`.
    kind: Literal["none", "date", "date_only", "datetime"]
    at: datetime | None = Field(default=None, description="RFC 3339; offset strongly preferred")
    on: date | None = None
    timezone: str | None = Field(default=None, description="IANA zone, e.g. America/Los_Angeles")

    def to_due(self) -> Due:
        for v in (self.at, self.on):
            if v is not None and not MIN_YEAR <= v.year <= MAX_YEAR:
                raise ValidationFailed(
                    f"Dates must be between {MIN_YEAR} and {MAX_YEAR}.", code="invalid_due_date"
                )
        if self.kind == "none":
            if self.at or self.on or self.timezone:
                raise ValidationFailed("A `none` due must be empty.", code="invalid_due")
            return NO_DUE
        if self.kind in ("date", "date_only"):
            if self.on is None or self.at is not None:
                raise ValidationFailed(
                    "A `date` due needs `on` (YYYY-MM-DD) only.", code="invalid_due"
                )
            return make_date_due(self.on, self.timezone)
        if self.at is None or self.on is not None:
            raise ValidationFailed("A `datetime` due needs `at`.", code="invalid_due")
        if not self.timezone:
            raise ValidationFailed(
                "A `datetime` due needs its IANA `timezone`.", code="timezone_required"
            )
        return make_datetime_due(self.at, self.timezone)


class RecurrenceIn(_In):
    freq: Literal["daily", "weekly", "monthly"]
    interval: int = Field(default=1, ge=1, le=12)
    weekdays: list[int] = Field(default_factory=list, max_length=7)
    month_day_rule: Literal["last_day", "skip"] = "last_day"
    count: int | None = Field(default=None, ge=1, le=1000)
    until: date | None = None


PriorityIn = int | Literal["someday", "low", "normal", "high", "critical_user_label"]


def _aware(v: datetime | None) -> datetime | None:
    if v is not None and v.tzinfo is None:
        raise ValidationFailed("Times need a UTC offset.", code="naive_datetime")
    return v


class LocationIn(_In):
    label: str = Field(min_length=1, max_length=120)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    radius_m: int = Field(default=150, ge=50, le=2000)
    on: Literal["arrive", "leave"] = "arrive"


class TaskCreateIn(_In):
    title: str = Field(min_length=1, max_length=1000)
    detail: str | None = Field(default=None, max_length=20000)
    priority: PriorityIn = 2
    due: DueIn = Field(default_factory=lambda: DueIn(kind="none"))
    security_domain: str = "personal"
    state: Literal["captured", "planned", "active", "waiting", "blocked"] = "planned"
    # NULL = owner default for the deadline kind (Settings > Notifications).
    reminder_policy: str | None = Field(default=None, max_length=40)
    remind_at: datetime | None = None
    notifications_muted: bool = False
    due_source_text: str | None = Field(default=None, max_length=500)
    recurrence: RecurrenceIn | None = None
    project: str | None = Field(default=None, max_length=80)
    parent_task_id: uuid.UUID | None = None
    is_habit: bool = False
    location_reminder: LocationIn | None = None


class TaskPatchIn(_In):
    title: str | None = Field(default=None, min_length=1, max_length=1000)
    detail: str | None = Field(default=None, max_length=20000)
    priority: PriorityIn | None = None
    due: DueIn | None = None
    security_domain: str | None = None
    state: (
        Literal["captured", "clarification_needed", "planned", "active", "waiting", "blocked"]
        | None
    ) = None
    reminder_policy: str | None = Field(default=None, max_length=40)
    remind_at: datetime | None = None
    notifications_muted: bool | None = None
    due_source_text: str | None = Field(default=None, max_length=500)
    recurrence: RecurrenceIn | None = None  # send null to stop repeating
    project: str | None = Field(default=None, max_length=80)  # null clears
    parent_task_id: uuid.UUID | None = None  # null makes it top-level
    is_habit: bool | None = None
    location_reminder: LocationIn | None = None  # null clears


class PlanIn(_In):
    task_ids: list[uuid.UUID] = Field(max_length=10)
    note: str | None = Field(default=None, max_length=500)


class ReminderActionIn(_In):
    client_event_id: uuid.UUID
    base_task_version: int | None = Field(default=None, ge=1)
    client_observed_at: datetime | None = None


class SnoozeIn(ReminderActionIn):
    duration_minutes: int = Field(default=15)


class ReminderPreviewIn(_In):
    due: DueIn = Field(default_factory=lambda: DueIn(kind="none"))
    priority: PriorityIn = 2
    reminder_policy: str | None = Field(default=None, max_length=40)
    remind_at: datetime | None = None


class FailedRequestIn(_In):
    request_id: str = Field(max_length=120)
    error_code: str = Field(max_length=60)


class ClientReceiptIn(_In):
    client_event_id: uuid.UUID
    device_id: uuid.UUID | None = None  # must equal the authenticated device if present
    schedule_revision: int = Field(ge=0)
    permission: Literal[
        "not_determined", "denied", "authorized", "provisional", "ephemeral", "unknown"
    ]
    observed_at: datetime
    timezone: str | None = Field(default=None, max_length=64)
    scheduled: list[str] = Field(default_factory=list, max_length=64)
    failed: list[FailedRequestIn] = Field(default_factory=list, max_length=64)
    pending_count: int = Field(ge=0, le=64)
    next_fire_at: datetime | None = None


HHMM = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]


class NotificationSettingsPatchIn(_In):
    default_timed_policy: str | None = Field(default=None, max_length=40)
    date_only_policy: str | None = Field(default=None, max_length=40)
    quiet_enabled: bool | None = None
    quiet_start: HHMM | None = None
    quiet_end: HHMM | None = None
    quiet_timezone: str | None = Field(default=None, max_length=64)
    quiet_action: Literal["defer", "suppress"] | None = None
    quiet_high_priority_action: Literal["defer", "allow"] | None = None
    redact_on_lock_screen: bool | None = None
    escalation_enabled: bool | None = None
    morning_checkin_enabled: bool | None = None
    morning_checkin_time: HHMM | None = None
    evening_review_enabled: bool | None = None
    evening_review_time: HHMM | None = None
    thread_brief_enabled: bool | None = None
    thread_brief_time: HHMM | None = None
    thread_wrap_enabled: bool | None = None
    thread_wrap_time: HHMM | None = None
    thread_nudges_enabled: bool | None = None
    thread_weekly_enabled: bool | None = None


class PolicyPatchIn(_In):
    offsets_minutes: list[int] | None = Field(default=None, max_length=6)
    date_only_time: HHMM | None = None
    escalate: bool | None = None
    escalation_delay_minutes: int | None = Field(default=None, ge=5, le=240)


class CompleteIn(_In):
    note: str | None = Field(default=None, max_length=2000)


class ReopenIn(_In):
    reason: str = Field(min_length=1, max_length=500)


class MessageIn(_In):
    client_message_id: uuid.UUID
    body: str = Field(min_length=1, max_length=20000)
    security_domain: str = "personal"


class PairStartIn(_In):
    platform: Literal["ios", "macos", "cli", "test"]
    device_name: str = Field(min_length=1, max_length=100)


class PairCompleteIn(_In):
    challenge_id: uuid.UUID
    code: str = Field(min_length=4, max_length=20)
    public_key: str | None = Field(default=None, max_length=200)  # base64 X9.63 P-256


class DeviceProofIn(_In):
    ts: int
    sig: str = Field(min_length=8, max_length=200)  # base64 DER ECDSA-SHA256


class RefreshIn(_In):
    refresh_token: str = Field(min_length=10, max_length=200)
    proof: DeviceProofIn | None = None


class TurnIn(_In):
    conversation_id: uuid.UUID | None = None
    client_event_id: uuid.UUID
    text: str = Field(default="", max_length=20000)
    attachment_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)
    requested_model_lane: Literal["fast", "balanced", "deep"] = "balanced"
    client_timezone: str | None = Field(default=None, max_length=64)
    security_domain: str = "personal"


class ConversationCreateIn(_In):
    title: str | None = Field(default=None, max_length=200)
    security_domain: str = "personal"


class ConversationPatchIn(_In):
    title: str | None = Field(default=None, max_length=200)
    archived: bool | None = None


class TranscriptionIn(_In):
    artifact_id: uuid.UUID
