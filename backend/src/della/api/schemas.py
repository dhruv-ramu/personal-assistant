"""Request DTOs. Responses are plain dicts built by the domain serializers."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from della.core.errors import ValidationFailed
from della.domain.dates import NO_DUE, Due, make_date_due, make_datetime_due


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DueIn(_In):
    kind: Literal["none", "date", "datetime"]
    at: datetime | None = Field(default=None, description="RFC 3339; offset strongly preferred")
    on: date | None = None
    timezone: str | None = Field(default=None, description="IANA zone, e.g. America/Los_Angeles")

    def to_due(self) -> Due:
        if self.kind == "none":
            if self.at or self.on or self.timezone:
                raise ValidationFailed("A `none` due must be empty.", code="invalid_due")
            return NO_DUE
        if self.kind == "date":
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


class TaskCreateIn(_In):
    title: str = Field(min_length=1, max_length=1000)
    detail: str | None = Field(default=None, max_length=20000)
    priority: int = Field(default=2, ge=0, le=4)
    due: DueIn = Field(default_factory=lambda: DueIn(kind="none"))
    security_domain: str = "personal"
    state: Literal["captured", "planned", "active", "waiting", "blocked"] = "planned"


class TaskPatchIn(_In):
    title: str | None = Field(default=None, min_length=1, max_length=1000)
    detail: str | None = Field(default=None, max_length=20000)
    priority: int | None = Field(default=None, ge=0, le=4)
    due: DueIn | None = None
    security_domain: str | None = None
    state: (
        Literal["captured", "clarification_needed", "planned", "active", "waiting", "blocked"]
        | None
    ) = None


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


class RefreshIn(_In):
    refresh_token: str = Field(min_length=10, max_length=200)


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
