"""SQLAlchemy models. Canonical state lives here; see docs/architecture.md.

Conventions: uuid4 primary keys, timestamptz in UTC, IANA zone names stored separately,
date-only deadlines stored as `date` (never midnight UTC). Every owner-scoped table carries
owner_id; content tables carry a security domain.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        dict[str, Any]: JSONB,
        uuid.UUID: UUID(as_uuid=True),
    }


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _ts(nullable: bool = False, server_now: bool = False) -> Mapped[Any]:
    return mapped_column(
        DateTime(timezone=True),
        nullable=nullable,
        server_default=text("now()") if server_now else None,
    )


# --------------------------------------------------------------------------- identity


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _id()
    display_name: Mapped[str] = mapped_column(String(200))
    locale: Mapped[str] = mapped_column(String(35), default="en-US")
    home_timezone: Mapped[str] = mapped_column(String(64))
    current_timezone: Mapped[str] = mapped_column(String(64))
    preferences_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = _ts()
    # Enforces the single-owner invariant at the database layer.
    singleton: Mapped[bool] = mapped_column(Boolean, default=True, unique=True)
    __table_args__ = (CheckConstraint("singleton", name="users_single_owner"),)


class SecurityDomain(Base):
    __tablename__ = "security_domains"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    slug: Mapped[str] = mapped_column(String(40))
    label: Mapped[str] = mapped_column(String(80))
    default_classification: Mapped[str] = mapped_column(String(20), default="private")
    __table_args__ = (
        UniqueConstraint("owner_id", "slug"),
        CheckConstraint(
            "default_classification IN ('private','restricted','shareable')",
            name="security_domains_classification",
        ),
    )


class PairingCode(Base):
    __tablename__ = "pairing_codes"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = _ts()
    expires_at: Mapped[datetime] = _ts()
    consumed_at: Mapped[datetime | None] = _ts(nullable=True)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    invalidated_at: Mapped[datetime | None] = _ts(nullable=True)


class PairingChallenge(Base):
    __tablename__ = "pairing_challenges"
    id: Mapped[uuid.UUID] = _id()
    platform: Mapped[str] = mapped_column(String(20))
    device_name: Mapped[str] = mapped_column(String(100))
    client_key: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _ts()
    expires_at: Mapped[datetime] = _ts()
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    completed_at: Mapped[datetime | None] = _ts(nullable=True)


class Device(Base):
    __tablename__ = "devices"
    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    platform: Mapped[str] = mapped_column(String(20))
    friendly_name: Mapped[str] = mapped_column(String(100))
    public_key_fingerprint: Mapped[str | None] = mapped_column(String(128))
    public_key: Mapped[str | None] = mapped_column(String(200))  # base64 X9.63 P-256 (B11)
    created_at: Mapped[datetime] = _ts()
    last_seen_at: Mapped[datetime | None] = _ts(nullable=True)
    revoked_at: Mapped[datetime | None] = _ts(nullable=True)
    push_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (
        CheckConstraint("platform IN ('ios','macos','cli','test')", name="devices_platform"),
    )


class AuthSession(Base):
    """One row per issued refresh token. Rotation creates a new row in the same family;
    presenting a rotated token is reuse and revokes the whole family."""

    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    device_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("devices.id"))
    family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    refresh_token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    access_token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    access_expires_at: Mapped[datetime] = _ts()
    expires_at: Mapped[datetime] = _ts()
    created_at: Mapped[datetime] = _ts()
    rotated_at: Mapped[datetime | None] = _ts(nullable=True)
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    revoked_at: Mapped[datetime | None] = _ts(nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(String(40))
    # Lost-response retry: a rotated token may be replayed once within the grace window.
    grace_used_at: Mapped[datetime | None] = _ts(nullable=True)


class AccessGrant(Base):
    """Which security domains a device may read/write. No model or tool can create grants."""

    __tablename__ = "access_grants"
    id: Mapped[uuid.UUID] = _id()
    device_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("devices.id"))
    domain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security_domains.id"))
    granted_at: Mapped[datetime] = _ts()
    revoked_at: Mapped[datetime | None] = _ts(nullable=True)
    __table_args__ = (UniqueConstraint("device_id", "domain_id"),)


class RateLimitEvent(Base):
    __tablename__ = "rate_limit_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    bucket: Mapped[str] = mapped_column(String(120))
    occurred_at: Mapped[datetime] = _ts()
    __table_args__ = (Index("rate_limit_bucket_time_idx", "bucket", "occurred_at"),)


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    scope: Mapped[str] = mapped_column(String(200))
    key: Mapped[str] = mapped_column(String(200))
    request_hash: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[int] = mapped_column(SmallInteger)
    response_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (UniqueConstraint("owner_id", "scope", "key"),)


# --------------------------------------------------------------------------- sources


class ExternalAccount(Base):
    __tablename__ = "external_accounts"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    provider: Mapped[str] = mapped_column(String(40))
    external_user_id: Mapped[str | None] = mapped_column(String(200))
    scopes_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    consent_state: Mapped[str] = mapped_column(String(30), default="none")
    status: Mapped[str] = mapped_column(String(30), default="not_configured")
    last_auth_at: Mapped[datetime | None] = _ts(nullable=True)
    last_successful_sync_at: Mapped[datetime | None] = _ts(nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(80))
    # Gate D: encrypted OAuth tokens (Fernet, key from DELLA_SECRET_KEY), domain, sync stamps.
    domain_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("security_domains.id"))
    refresh_token_enc: Mapped[str | None] = mapped_column(Text)
    access_token_enc: Mapped[str | None] = mapped_column(Text)
    access_expires_at: Mapped[datetime | None] = _ts(nullable=True)
    last_attempt_at: Mapped[datetime | None] = _ts(nullable=True)
    created_at: Mapped[datetime | None] = _ts(nullable=True)
    __table_args__ = (
        CheckConstraint(
            "status IN ('connected','degraded','auth_required','policy_blocked',"
            "'disabled','not_configured')",
            name="external_accounts_status",
        ),
        Index(
            "external_accounts_owner_provider_uq",
            "owner_id",
            "provider",
            unique=True,
        ),
    )


class OAuthState(Base):
    """One-time OAuth `state` + PKCE verifier (encrypted), bound to owner/device, 10-minute life."""

    __tablename__ = "oauth_states"
    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    device_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("devices.id"))
    provider: Mapped[str] = mapped_column(String(40))
    domain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security_domains.id"))
    verifier_enc: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _ts()
    expires_at: Mapped[datetime] = _ts()
    used_at: Mapped[datetime | None] = _ts(nullable=True)


class CalendarSyncState(Base):
    __tablename__ = "calendar_sync_state"
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("external_accounts.id"), primary_key=True
    )
    calendar_id: Mapped[str] = mapped_column(String(300), primary_key=True)
    sync_token: Mapped[str | None] = mapped_column(Text)
    last_full_sync_at: Mapped[datetime | None] = _ts(nullable=True)
    last_sync_at: Mapped[datetime | None] = _ts(nullable=True)


class CalendarEvent(Base):
    """Read-only mirror of external calendar events. The provider is authoritative."""

    __tablename__ = "calendar_events"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    domain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security_domains.id"))
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("external_accounts.id"))
    calendar_id: Mapped[str] = mapped_column(String(300))
    provider_event_id: Mapped[str] = mapped_column(String(1100))
    ical_uid: Mapped[str | None] = mapped_column(String(1100))
    recurring_event_id: Mapped[str | None] = mapped_column(String(1100))
    status: Mapped[str] = mapped_column(String(20))
    summary: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(Text)
    start_at: Mapped[datetime | None] = _ts(nullable=True)
    end_at: Mapped[datetime | None] = _ts(nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    timezone: Mapped[str | None] = mapped_column(String(64))
    provider_updated: Mapped[datetime | None] = _ts(nullable=True)
    etag: Mapped[str | None] = mapped_column(String(200))
    synced_at: Mapped[datetime] = _ts()
    __table_args__ = (
        UniqueConstraint("account_id", "calendar_id", "provider_event_id"),
        Index("calendar_events_owner_start_idx", "owner_id", "start_at"),
        CheckConstraint(
            "(start_at IS NOT NULL) <> (start_date IS NOT NULL)", name="calendar_events_one_start"
        ),
    )


class IngestionEvent(Base):
    __tablename__ = "ingestion_events"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    domain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security_domains.id"))
    channel: Mapped[str] = mapped_column(String(40))
    external_key: Mapped[str | None] = mapped_column(String(200))
    content_hash: Mapped[str] = mapped_column(String(64))
    raw_artifact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("artifacts.id"))
    occurred_at: Mapped[datetime] = _ts()
    received_at: Mapped[datetime] = _ts()
    processing_state: Mapped[str] = mapped_column(String(30), default="persisted")
    failure_reason: Mapped[str | None] = mapped_column(String(200))
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    trace_id: Mapped[str] = mapped_column(String(64))
    __table_args__ = (
        UniqueConstraint("owner_id", "channel", "external_key"),
        CheckConstraint(
            "processing_state IN ('received','persisted','queued','extracting','normalized',"
            "'applied','complete','needs_review','retryable_failure','permanent_failure',"
            "'quarantined')",
            name="ingestion_events_state",
        ),
    )


class Artifact(Base):
    """Original captured content (Gate B+). Binary data lives in object storage, not here."""

    __tablename__ = "artifacts"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    domain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security_domains.id"))
    provider_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("external_accounts.id")
    )
    uri: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    mime_type: Mapped[str] = mapped_column(String(120))
    filename: Mapped[str | None] = mapped_column(String(255))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    captured_at: Mapped[datetime] = _ts()
    source_url: Mapped[str | None] = mapped_column(Text)
    classification: Mapped[str] = mapped_column(String(20), default="private")
    scanning_state: Mapped[str] = mapped_column(String(20), default="pending")
    index_state: Mapped[str] = mapped_column(String(20), default="pending")
    kind: Mapped[str | None] = mapped_column(String(10))
    storage_key: Mapped[str | None] = mapped_column(String(200), unique=True)
    processing_state: Mapped[str] = mapped_column(String(20), default="ready")
    extraction_error: Mapped[str | None] = mapped_column(String(200))
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    page_count: Mapped[int | None] = mapped_column(Integer)
    device_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("devices.id"))
    retention_policy: Mapped[str] = mapped_column(String(30), default="keep_until_deleted")
    deleted_at: Mapped[datetime | None] = _ts(nullable=True)
    __table_args__ = (
        CheckConstraint(
            "kind IS NULL OR kind IN ('image','audio','pdf','text')", name="artifacts_kind"
        ),
        CheckConstraint(
            "processing_state IN ('processing','ready','requires_ocr','failed','deleted')",
            name="artifacts_processing_state",
        ),
        Index(
            "artifacts_owner_sha_live_idx",
            "owner_id",
            "domain_id",
            "sha256",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class ArtifactSegment(Base):
    """Extracted text with source spans (PDF page / offsets). Provenance for grounding."""

    __tablename__ = "artifact_segments"
    id: Mapped[uuid.UUID] = _id()
    artifact_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("artifacts.id"))
    ordinal: Mapped[int] = mapped_column(Integer)
    page_number: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    start_offset: Mapped[int] = mapped_column(Integer)
    end_offset: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = _ts()
    search_tsv: Mapped[Any] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', coalesce(text, ''))", persisted=True)
    )
    __table_args__ = (
        UniqueConstraint("artifact_id", "ordinal"),
        Index("artifact_segments_search_idx", "search_tsv", postgresql_using="gin"),
    )


class MessageAttachment(Base):
    __tablename__ = "message_attachments"
    message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("messages.id"), primary_key=True)
    artifact_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("artifacts.id"), primary_key=True)
    ordinal: Mapped[int] = mapped_column(SmallInteger)


# --------------------------------------------------------------------------- memory (stubs)


class Entity(Base):
    __tablename__ = "entities"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    domain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security_domains.id"))
    entity_type: Mapped[str] = mapped_column(String(40))
    canonical_label: Mapped[str] = mapped_column(String(300))
    normalized_label: Mapped[str] = mapped_column(String(300))
    properties_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    confidence_state: Mapped[str] = mapped_column(String(20), default="user_confirmed")
    created_at: Mapped[datetime] = _ts()


class Memory(Base):
    __tablename__ = "memories"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    domain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security_domains.id"))
    kind: Mapped[str] = mapped_column(String(20))
    subject_entity_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("entities.id"))
    subject_text: Mapped[str] = mapped_column(Text)
    predicate: Mapped[str] = mapped_column(String(80))
    object_text: Mapped[str] = mapped_column(Text)
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("messages.id"))
    evidence_artifact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("artifacts.id"))
    recorded_at: Mapped[datetime] = _ts()
    valid_from: Mapped[datetime | None] = _ts(nullable=True)
    valid_to: Mapped[datetime | None] = _ts(nullable=True)
    last_confirmed_at: Mapped[datetime | None] = _ts(nullable=True)
    source_confidence: Mapped[str] = mapped_column(String(20))
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("memories.id"))
    classification: Mapped[str] = mapped_column(String(20), default="private")
    # Gate C: owner note, soft delete, lexical index (generated, never written by the app).
    note: Mapped[str | None] = mapped_column(String(2000))
    deleted_at: Mapped[datetime | None] = _ts(nullable=True)
    search_tsv: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('english', coalesce(subject_text, '') || ' ' || coalesce(predicate, '')"
            " || ' ' || coalesce(object_text, '') || ' ' || coalesce(note, ''))",
            persisted=True,
        ),
    )
    __table_args__ = (
        Index("memories_search_idx", "search_tsv", postgresql_using="gin"),
        CheckConstraint(
            "kind IN ('semantic','episodic','procedural','prospective','spatial','decision')",
            name="memories_kind",
        ),
        CheckConstraint(
            "source_confidence IN ('user_confirmed','source_extracted','inferred',"
            "'conflicted','outdated')",
            name="memories_confidence",
        ),
        Index("memories_domain_valid_to_idx", "domain_id", "valid_to"),
    )


# --------------------------------------------------------------------------- chat


class Message(Base):
    """Append-only conversation log."""

    __tablename__ = "messages"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    domain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security_domains.id"))
    role: Mapped[str] = mapped_column(String(20))
    body: Mapped[str] = mapped_column(Text)
    device_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("devices.id"))
    client_message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    ingestion_event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ingestion_events.id"))
    reply_to_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("messages.id"))
    model_provider: Mapped[str | None] = mapped_column(String(40))
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)
    proposal_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    proposal_state: Mapped[str | None] = mapped_column(String(20))
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), unique=True)
    created_at: Mapped[datetime] = _ts()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    # pending -> processing -> completed | failed | interrupted | cancelled (assistant replies);
    # user messages are written `completed`. Finalized rows are never rewritten.
    status: Mapped[str] = mapped_column(String(20), default="completed")
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    sources_json: Mapped[list[Any] | None] = mapped_column(JSONB)
    updated_at: Mapped[datetime | None] = _ts(nullable=True)
    # Owner-side message metadata (the body stays append-only): pin, tapback, linked task.
    pinned_at: Mapped[datetime | None] = _ts(nullable=True)
    reaction: Mapped[str | None] = mapped_column(String(16))
    ref_task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    __table_args__ = (
        CheckConstraint("role IN ('user','assistant','system')", name="messages_role"),
        CheckConstraint(
            "char_length(body) <= 200000 AND (role = 'assistant' OR char_length(body) >= 1)",
            name="messages_body_len_v2",
        ),
        CheckConstraint(
            "status IN ('pending','processing','completed','failed','interrupted','cancelled')",
            name="messages_status",
        ),
        Index("messages_conversation_seq_idx", "conversation_id", "seq"),
        CheckConstraint(
            "proposal_state IS NULL OR proposal_state IN ('proposed','confirmed','dismissed')",
            name="messages_proposal_state",
        ),
        UniqueConstraint("owner_id", "client_message_id"),
        Index("messages_owner_seq_idx", "owner_id", "seq"),
        Index(
            "messages_one_reply_idx",
            "reply_to_id",
            unique=True,
            postgresql_where=text("role = 'assistant'"),
        ),
    )


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    domain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security_domains.id"))
    title: Mapped[str] = mapped_column(String(200))
    last_message_preview: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    archived_at: Mapped[datetime | None] = _ts(nullable=True)
    version: Mapped[int] = mapped_column(BigInteger, default=1)
    # The owner's one continuous thread with Della (iMessage-style). New turns go here by default.
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    __table_args__ = (
        Index("conversations_owner_updated_idx", "owner_id", "updated_at"),
        Index(
            "conversations_one_primary_uq",
            "owner_id",
            unique=True,
            postgresql_where=text("is_primary"),
        ),
    )


class AIRun(Base):
    __tablename__ = "ai_runs"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    user_message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("messages.id"), unique=True)
    assistant_message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("messages.id"), unique=True)
    provider: Mapped[str] = mapped_column(String(30))
    model_id: Mapped[str] = mapped_column(String(100))
    lane: Mapped[str] = mapped_column(String(20))
    state: Mapped[str] = mapped_column(String(20), default="queued")
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    estimated_cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    final_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    usage_source: Mapped[str] = mapped_column(String(20), default="reserved")
    created_at: Mapped[datetime] = _ts()
    started_at: Mapped[datetime | None] = _ts(nullable=True)
    finished_at: Mapped[datetime | None] = _ts(nullable=True)
    last_event_seq: Mapped[int] = mapped_column(BigInteger, default=0)
    context_limited: Mapped[bool] = mapped_column(Boolean, default=False)
    error_class: Mapped[str | None] = mapped_column(String(60))
    error_safe_message: Mapped[str | None] = mapped_column(String(300))
    provider_request_id: Mapped[str | None] = mapped_column(String(120))
    trace_id: Mapped[str | None] = mapped_column(String(64))
    __table_args__ = (
        CheckConstraint(
            "state IN ('queued','running','completed','failed','interrupted',"
            "'cancel_requested','cancelled','budget_rejected')",
            name="ai_runs_state",
        ),
        Index("ai_runs_owner_state_idx", "owner_id", "state"),
    )


class AIRunEvent(Base):
    """Replayable, at-least-once event log for a run. `seq` is monotonic per run."""

    __tablename__ = "ai_run_events"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_runs.id"))
    seq: Mapped[int] = mapped_column(BigInteger)
    type: Mapped[str] = mapped_column(String(30))
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (UniqueConstraint("run_id", "seq"),)


class AIUsageLedger(Base):
    """Budget reservations and settled usage. Money is NUMERIC, never float."""

    __tablename__ = "ai_usage_ledger"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ai_runs.id"), unique=True)
    transcription_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("transcription_jobs.id"), unique=True
    )
    kind: Mapped[str] = mapped_column(String(20))
    provider: Mapped[str] = mapped_column(String(30))
    model_id: Mapped[str] = mapped_column(String(100))
    billing_day: Mapped[date] = mapped_column(Date)
    billing_month: Mapped[str] = mapped_column(String(7))
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    reserved_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    actual_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    audio_seconds: Mapped[int | None] = mapped_column(Integer)
    pricing_version: Mapped[str] = mapped_column(String(40))
    usage_source: Mapped[str] = mapped_column(String(20))
    state: Mapped[str] = mapped_column(String(20), default="reserved")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    __table_args__ = (
        CheckConstraint("state IN ('reserved','settled','released')", name="ai_ledger_state"),
        CheckConstraint(
            "usage_source IN ('reserved','provider_final','estimate','unavailable','mock')",
            name="ai_ledger_usage_source",
        ),
        Index("ai_ledger_owner_month_idx", "owner_id", "billing_month"),
    )


class TranscriptionJob(Base):
    __tablename__ = "transcription_jobs"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    artifact_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("artifacts.id"))
    provider: Mapped[str] = mapped_column(String(30))
    model_id: Mapped[str] = mapped_column(String(100))
    state: Mapped[str] = mapped_column(String(20), default="queued")
    transcript_text: Mapped[str | None] = mapped_column(Text)
    segments_json: Mapped[list[Any] | None] = mapped_column(JSONB)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)
    error_code: Mapped[str | None] = mapped_column(String(60))
    error_safe_message: Mapped[str | None] = mapped_column(String(300))
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    created_at: Mapped[datetime] = _ts()
    finished_at: Mapped[datetime | None] = _ts(nullable=True)
    __table_args__ = (
        CheckConstraint(
            "state IN ('queued','processing','completed','failed')", name="transcription_jobs_state"
        ),
        Index(
            "transcription_one_live_idx",
            "artifact_id",
            "provider",
            "model_id",
            unique=True,
            postgresql_where=text("state <> 'failed'"),
        ),
    )


# --------------------------------------------------------------------------- tasks


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    domain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security_domains.id"))
    title: Mapped[str] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(30), default="planned")
    priority: Mapped[int] = mapped_column(SmallInteger, default=2)
    due_kind: Mapped[str] = mapped_column(String(10), default="none")
    due_at: Mapped[datetime | None] = _ts(nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date)
    due_timezone: Mapped[str | None] = mapped_column(String(64))
    source_kind: Mapped[str] = mapped_column(String(30))
    source_ref: Mapped[str | None] = mapped_column(String(200))
    source_event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ingestion_events.id"))
    completed_at: Mapped[datetime | None] = _ts(nullable=True)
    version: Mapped[int] = mapped_column(BigInteger, default=1)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    deleted_at: Mapped[datetime | None] = _ts(nullable=True)
    # Gate B2: reminder selection. NULL policy = the owner's default for the deadline kind.
    reminder_policy: Mapped[str | None] = mapped_column(String(40))
    remind_at: Mapped[datetime | None] = _ts(nullable=True)  # manual reminder, independent of due
    notifications_muted: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    due_source_text: Mapped[str | None] = mapped_column(String(500))
    # Gate B3: recurrence subset. Only the next occurrence is materialized (on completion).
    recurrence: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    series_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    occurrence_index: Mapped[int | None] = mapped_column(Integer)
    occurrence_on: Mapped[date | None] = mapped_column(Date)
    # Projects (free-form label), one level of subtasks, habits, on-device location reminders.
    project: Mapped[str | None] = mapped_column(String(80))
    parent_task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"))
    is_habit: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    location_reminder: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    __table_args__ = (
        Index(
            "tasks_series_occurrence_uq",
            "series_id",
            "occurrence_on",
            unique=True,
            postgresql_where=text("series_id IS NOT NULL"),
        ),
        Index(
            "tasks_parent_idx",
            "parent_task_id",
            postgresql_where=text("parent_task_id IS NOT NULL"),
        ),
        CheckConstraint("char_length(title) BETWEEN 1 AND 1000", name="tasks_title_len"),
        CheckConstraint("priority BETWEEN 0 AND 4", name="tasks_priority_range"),
        CheckConstraint(
            "state IN ('captured','clarification_needed','planned','active','waiting',"
            "'blocked','completed','cancelled')",
            name="tasks_state",
        ),
        CheckConstraint(
            "(due_kind = 'none' AND due_at IS NULL AND due_date IS NULL) OR "
            "(due_kind = 'datetime' AND due_at IS NOT NULL AND due_date IS NULL "
            " AND due_timezone IS NOT NULL) OR "
            "(due_kind = 'date' AND due_date IS NOT NULL AND due_at IS NULL)",
            name="tasks_due_shape",
        ),
        CheckConstraint(
            "(state = 'completed') = (completed_at IS NOT NULL)", name="tasks_completed_at"
        ),
        Index("tasks_owner_state_due_idx", "owner_id", "state", "due_at"),
    )


class TaskEvent(Base):
    """Append-only task history."""

    __tablename__ = "task_events"
    id: Mapped[uuid.UUID] = _id()
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(30))
    previous_state: Mapped[str | None] = mapped_column(String(30))
    new_state: Mapped[str | None] = mapped_column(String(30))
    task_version: Mapped[int] = mapped_column(BigInteger)
    change_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    actor_kind: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[str | None] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = _ts()


REMINDER_STATES = (
    "scheduled",  # planned; may be on a device's local schedule
    "fired",  # its time passed while the server was running (not proof anyone saw it)
    "acknowledged",  # the owner said they noticed it (the task is NOT completed by this)
    "snoozed",  # replaced by a child `snooze` instance; the due date is unchanged
    "superseded",  # a newer plan for the task replaced it
    "cancelled",  # task completed/cancelled/muted
    "obsolete",  # the worker found it no longer applicable at fire time
    "expired",
)
REMINDER_KINDS = ("due", "deadline_offset", "date_only", "manual", "snooze", "escalation")


class ReminderInstance(Base):
    """One planned alert. Immutable apart from `state` and its timestamps: a change of plan
    creates new rows and supersedes old ones, so ids are stable notification identifiers."""

    __tablename__ = "reminder_instances"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    domain_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("security_domains.id"))
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), index=True)
    task_version: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(30))
    offset_minutes: Mapped[int | None] = mapped_column(Integer)
    fire_at: Mapped[datetime] = _ts()
    state: Mapped[str] = mapped_column(String(20), default="scheduled")
    escalation_stage: Mapped[int] = mapped_column(SmallInteger, default=0)
    snooze_count: Mapped[int] = mapped_column(SmallInteger, default=0, server_default=text("0"))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("reminder_instances.id"))
    policy_slug: Mapped[str | None] = mapped_column(String(40))
    policy_version: Mapped[int | None] = mapped_column(Integer)
    schedule_revision: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id"))
    fired_at: Mapped[datetime | None] = _ts(nullable=True)
    acknowledged_at: Mapped[datetime | None] = _ts(nullable=True)
    snoozed_at: Mapped[datetime | None] = _ts(nullable=True)
    cancelled_at: Mapped[datetime | None] = _ts(nullable=True)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (
        CheckConstraint(
            "state IN (" + ",".join(f"'{x}'" for x in REMINDER_STATES) + ")",
            name="reminder_instances_state_v2",
        ),
        CheckConstraint(
            "kind IN (" + ",".join(f"'{x}'" for x in REMINDER_KINDS) + ")",
            name="reminder_instances_kind",
        ),
        CheckConstraint("snooze_count BETWEEN 0 AND 100", name="reminder_instances_snooze_count"),
        Index("reminder_instances_owner_fire_idx", "owner_id", "fire_at"),
        # Never two live reminders for the same task/kind/instant/stage.
        Index(
            "reminder_instances_live_uq",
            "task_id",
            "kind",
            "fire_at",
            "escalation_stage",
            unique=True,
            postgresql_where=text("state = 'scheduled'"),
        ),
    )


class NotificationAttempt(Base):
    """Channel-level facts. `local_schedule_confirmed` = iOS accepted a pending request (reported
    by the device); `accepted_by_mock_sink` = test sink. None of these prove a human saw it."""

    __tablename__ = "notification_attempts"
    id: Mapped[uuid.UUID] = _id()
    reminder_instance_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reminder_instances.id"))
    channel: Mapped[str] = mapped_column(String(30))
    attempted_at: Mapped[datetime] = _ts()
    device_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("devices.id"))
    request_id: Mapped[str | None] = mapped_column(String(120))
    schedule_revision: Mapped[int | None] = mapped_column(BigInteger)
    provider_response_status: Mapped[int | None] = mapped_column(Integer)
    provider_error: Mapped[str | None] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(String(30))
    __table_args__ = (
        CheckConstraint(
            "channel IN ('mock_sink','apns','local','local_iphone')",
            name="notification_attempts_channel_v2",
        ),
        CheckConstraint(
            "state IN ('accepted_by_mock_sink','accepted_by_provider','failed','not_configured',"
            "'local_schedule_confirmed','local_schedule_failed')",
            name="notification_attempts_state_v2",
        ),
        Index(
            "notification_attempts_local_uq",
            "reminder_instance_id",
            "device_id",
            "state",
            unique=True,
            postgresql_where=text("channel = 'local_iphone'"),
        ),
    )


class ReminderPolicy(Base):
    """Owner-scoped reminder templates. Defaults are created deterministically in code."""

    __tablename__ = "reminder_policies"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    slug: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(80))
    applies_to: Mapped[str] = mapped_column(String(10))
    offsets_minutes: Mapped[list[int]] = mapped_column(JSONB, default=list)
    date_only_time: Mapped[str | None] = mapped_column(String(5))
    escalate: Mapped[bool] = mapped_column(Boolean, default=False)
    escalation_delay_minutes: Mapped[int] = mapped_column(Integer, default=15)
    max_escalations: Mapped[int] = mapped_column(SmallInteger, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    __table_args__ = (
        UniqueConstraint("owner_id", "slug"),
        CheckConstraint("applies_to IN ('timed','date_only')", name="reminder_policies_applies"),
        CheckConstraint("max_escalations BETWEEN 0 AND 1", name="reminder_policies_max_esc"),
        CheckConstraint(
            "escalation_delay_minutes BETWEEN 5 AND 240", name="reminder_policies_esc_delay"
        ),
    )


class NotificationPreferences(Base):
    """Per-owner notification settings. The row is also the owner's *schedule lock*: every change
    to reminder instances takes `FOR UPDATE` on it first and bumps `schedule_revision`."""

    __tablename__ = "notification_preferences"
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    default_timed_policy: Mapped[str] = mapped_column(String(40), default="standard")
    date_only_policy: Mapped[str] = mapped_column(String(40), default="date_only_none")
    quiet_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    quiet_start: Mapped[str] = mapped_column(String(5), default="22:00")
    quiet_end: Mapped[str] = mapped_column(String(5), default="08:00")
    quiet_timezone: Mapped[str | None] = mapped_column(String(64))  # NULL = owner home zone
    quiet_action: Mapped[str] = mapped_column(String(10), default="defer")
    quiet_high_priority_action: Mapped[str] = mapped_column(String(10), default="defer")
    redact_on_lock_screen: Mapped[bool] = mapped_column(Boolean, default=True)
    escalation_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    morning_checkin_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    morning_checkin_time: Mapped[str] = mapped_column(String(5), default="08:30")
    evening_review_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    evening_review_time: Mapped[str] = mapped_column(String(5), default="20:30")
    # Della writes first (ADR-0007): rule-written messages in the thread. No model calls.
    thread_brief_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    thread_brief_time: Mapped[str] = mapped_column(
        String(5), default="08:00", server_default="08:00"
    )
    thread_wrap_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    thread_wrap_time: Mapped[str] = mapped_column(
        String(5), default="20:00", server_default="20:00"
    )
    thread_nudges_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    thread_weekly_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    schedule_revision: Mapped[int] = mapped_column(BigInteger, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = _ts()
    __table_args__ = (
        CheckConstraint("quiet_action IN ('defer','suppress')", name="notif_prefs_quiet_action"),
        CheckConstraint(
            "quiet_high_priority_action IN ('defer','allow')", name="notif_prefs_quiet_high"
        ),
    )


class DailyPlan(Base):
    """Owner-confirmed shortlist of existing tasks for one local day. Nothing is auto-planned."""

    __tablename__ = "daily_plans"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    plan_date: Mapped[date] = mapped_column(Date)
    task_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    note: Mapped[str | None] = mapped_column(String(500))
    confirmed_at: Mapped[datetime] = _ts()
    reviewed_at: Mapped[datetime | None] = _ts(nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (UniqueConstraint("owner_id", "plan_date"),)


class ChangeLog(Base):
    """Append-only feed of canonical entity changes for device sync. Written by database
    triggers (migration 0008), never by application code, so no write path can skip it."""

    __tablename__ = "change_log"
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    entity_type: Mapped[str] = mapped_column(String(20))
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    op: Mapped[str] = mapped_column(String(10))
    changed_at: Mapped[datetime] = _ts(server_now=True)
    __table_args__ = (
        CheckConstraint("op IN ('upsert','delete')", name="change_log_op"),
        Index("change_log_owner_seq_idx", "owner_id", "seq"),
    )


class ProactivePost(Base):
    """One row per message Della posted on its own (brief, wrap-up, nudge). The unique key makes
    every post happen at most once, even if the scheduler runs twice or restarts mid-tick."""

    __tablename__ = "proactive_posts"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(20))
    key: Mapped[str] = mapped_column(String(160))
    local_date: Mapped[date] = mapped_column(Date)
    message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("messages.id"))
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (
        UniqueConstraint("owner_id", "key", name="proactive_posts_owner_key_uq"),
        CheckConstraint(
            "kind IN ('brief','wrap','nudge','weekly')", name="proactive_posts_kind_v2"
        ),
        Index("proactive_posts_owner_date_idx", "owner_id", "local_date"),
    )


class SuggestionDismissal(Base):
    """Owner dismissed a proactive suggestion; it stays hidden until `hidden_until`."""

    __tablename__ = "suggestion_dismissals"
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    dismissed_at: Mapped[datetime] = _ts()
    hidden_until: Mapped[datetime] = _ts()


class ScheduleRevision(Base):
    """Append-only log of schedule generations (why the owner's reminder set changed)."""

    __tablename__ = "notification_schedule_revisions"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    revision: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (UniqueConstraint("owner_id", "revision"),)


class NotificationInteraction(Base):
    """Owner actions on a reminder (acknowledge/snooze/open). Unique client event id makes
    redelivered actions idempotent; the stored outcome is replayed."""

    __tablename__ = "notification_interactions"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    client_event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    device_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("devices.id"))
    reminder_instance_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reminder_instances.id"))
    action: Mapped[str] = mapped_column(String(20))
    occurred_at: Mapped[datetime | None] = _ts(nullable=True)  # client clock, informational
    received_at: Mapped[datetime] = _ts()
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(20))
    result_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    __table_args__ = (
        UniqueConstraint("owner_id", "client_event_id"),
        CheckConstraint(
            "action IN ('acknowledge','snooze','open','dismiss')", name="notif_interactions_action"
        ),
        CheckConstraint("outcome IN ('applied','noop','stale')", name="notif_interactions_outcome"),
    )


class DeviceNotificationState(Base):
    """What a device last told us about its local notification state. Permission is per device
    and re-reported on every sync; it is never assumed to stay granted."""

    __tablename__ = "device_notification_settings"
    device_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("devices.id"), primary_key=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    permission: Mapped[str] = mapped_column(String(20), default="unknown")
    permission_observed_at: Mapped[datetime | None] = _ts(nullable=True)
    last_schedule_fetch_at: Mapped[datetime | None] = _ts(nullable=True)
    last_fetched_revision: Mapped[int | None] = mapped_column(BigInteger)
    last_receipt_at: Mapped[datetime | None] = _ts(nullable=True)
    last_applied_revision: Mapped[int | None] = mapped_column(BigInteger)
    pending_local_count: Mapped[int | None] = mapped_column(Integer)
    next_local_fire_at: Mapped[datetime | None] = _ts(nullable=True)
    active_timezone: Mapped[str | None] = mapped_column(String(64))
    last_error: Mapped[str | None] = mapped_column(String(200))
    updated_at: Mapped[datetime] = _ts()
    __table_args__ = (
        CheckConstraint(
            "permission IN ('unknown','not_determined','denied','authorized','provisional',"
            "'ephemeral')",
            name="device_notif_permission",
        ),
    )


# --------------------------------------------------------------------------- operations


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[uuid.UUID] = _id()
    kind: Mapped[str] = mapped_column(String(60))
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    run_at: Mapped[datetime] = _ts()
    state: Mapped[str] = mapped_column(String(20), default="pending")
    priority: Mapped[int] = mapped_column(SmallInteger, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    locked_by: Mapped[str | None] = mapped_column(String(100))
    lease_expires_at: Mapped[datetime | None] = _ts(nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    trace_id: Mapped[str | None] = mapped_column(String(64))
    last_error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = _ts()
    completed_at: Mapped[datetime | None] = _ts(nullable=True)
    __table_args__ = (
        CheckConstraint(
            "state IN ('pending','leased','retry','succeeded','dead','cancelled')",
            name="jobs_state",
        ),
        CheckConstraint("attempts >= 0", name="jobs_attempts_nonneg"),
        CheckConstraint("max_attempts BETWEEN 1 AND 50", name="jobs_max_attempts_range"),
        Index(
            "jobs_ready_idx",
            "run_at",
            postgresql_where=text("state IN ('pending','retry')"),
        ),
        Index("jobs_leased_idx", "lease_expires_at", postgresql_where=text("state = 'leased'")),
    )


class DeadLetter(Base):
    __tablename__ = "dead_letters"
    id: Mapped[uuid.UUID] = _id()
    original_job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id"))
    kind: Mapped[str] = mapped_column(String(60))
    error_class: Mapped[str] = mapped_column(String(100))
    payload_redacted: Mapped[dict[str, Any]] = mapped_column(JSONB)
    failed_at: Mapped[datetime] = _ts()
    action_needed: Mapped[str] = mapped_column(String(200))


class Heartbeat(Base):
    __tablename__ = "heartbeats"
    component: Mapped[str] = mapped_column(String(40), primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(100))
    last_tick_at: Mapped[datetime] = _ts()
    details_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class AuditLog(Base):
    """Append-only. metadata is redacted before insert."""

    __tablename__ = "audit_logs"
    id: Mapped[uuid.UUID] = _id()
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    actor_kind: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(60))
    object_kind: Mapped[str | None] = mapped_column(String(40))
    object_id: Mapped[str | None] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(30))
    trace_id: Mapped[str] = mapped_column(String(64))
    permitted: Mapped[bool] = mapped_column(Boolean)
    result_code: Mapped[str] = mapped_column(String(40))
    occurred_at: Mapped[datetime] = _ts()
    metadata_redacted: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    __table_args__ = (Index("audit_logs_owner_time_idx", "owner_id", "occurred_at"),)
