"""Typed contracts between a model provider and the rest of the system.

Providers return untrusted JSON. It is validated here; nothing a provider returns can write to
the database. Writes happen only via `llm.tools` after explicit owner confirmation."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DueSpec(_Strict):
    kind: Literal["none", "date", "datetime"]
    at: datetime | None = None
    on: date | None = None
    timezone: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> DueSpec:
        if self.kind == "datetime" and (
            self.at is None or self.at.tzinfo is None or not self.timezone
        ):
            raise ValueError("datetime due requires an offset-aware `at` and a `timezone`")
        if self.kind == "date" and self.on is None:
            raise ValueError("date due requires `on`")
        if self.kind == "none" and (self.at or self.on):
            raise ValueError("none due must not carry a value")
        return self


class ChatReply(_Strict):
    type: Literal["chat"] = "chat"
    text: str = Field(min_length=1, max_length=8000)


class TaskProposal(_Strict):
    type: Literal["task_proposal"] = "task_proposal"
    text: str = Field(min_length=1, max_length=2000)
    title: str = Field(min_length=1, max_length=1000)
    due: DueSpec
    priority: int = Field(default=2, ge=0, le=4)
    # Gate B2: optional reminder template and the owner's original words for the deadline.
    reminder_policy: Literal["none", "minimal", "standard", "high_attention"] | None = None
    due_source_text: str | None = Field(default=None, max_length=500)


class MemoryProposal(_Strict):
    type: Literal["memory_proposal"] = "memory_proposal"
    text: str = Field(min_length=1, max_length=2000)
    kind: Literal["spatial", "semantic", "episodic", "procedural", "prospective", "decision"]
    subject: str = Field(min_length=1, max_length=300)
    predicate: str = Field(min_length=1, max_length=80)
    object: str = Field(min_length=1, max_length=1000)


class Clarification(_Strict):
    type: Literal["clarification"] = "clarification"
    text: str = Field(min_length=1, max_length=2000)
    missing: list[str] = Field(default_factory=list)


ModelOutput = Annotated[
    ChatReply | TaskProposal | MemoryProposal | Clarification, Field(discriminator="type")
]
MODEL_OUTPUT = TypeAdapter(ModelOutput)
PROPOSAL_TYPES = (TaskProposal, MemoryProposal)
