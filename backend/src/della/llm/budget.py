"""Atomic AI budget reservation. A per-owner row lock serialises reservations, so concurrent turns
cannot jointly exceed the configured caps. Reservations are conservative upper bounds; settlement
records provider-reported usage when available and says so (`usage_source`)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from della.config import Settings
from della.core.errors import AppError
from della.models import AIUsageLedger, User

ZERO = Decimal("0")


class BudgetExhausted(AppError):
    status_code = 402
    code = "budget_exhausted"


@dataclass(frozen=True)
class Spend:
    day_usd: Decimal
    month_usd: Decimal


def _committed(
    session: Session, owner_id: uuid.UUID, *, day: str | None = None, month: str | None = None
) -> Decimal:
    amount = func.coalesce(AIUsageLedger.actual_usd, AIUsageLedger.reserved_usd)
    q = select(func.coalesce(func.sum(amount), 0)).where(
        AIUsageLedger.owner_id == owner_id, AIUsageLedger.state.in_(("reserved", "settled"))
    )
    if day is not None:
        q = q.where(AIUsageLedger.billing_day == datetime.fromisoformat(day).date())
    if month is not None:
        q = q.where(AIUsageLedger.billing_month == month)
    return Decimal(session.scalar(q) or 0)


def spend(session: Session, owner_id: uuid.UUID, now: datetime) -> Spend:
    return Spend(
        _committed(session, owner_id, day=now.date().isoformat()),
        _committed(session, owner_id, month=now.strftime("%Y-%m")),
    )


def lock_owner(session: Session, owner_id: uuid.UUID) -> None:
    """Serialise budget decisions per owner. FOR NO KEY UPDATE does not conflict with the
    KEY SHARE locks that foreign-key inserts take on `users`, so it can't deadlock with them.
    Callers take it first, before inserting rows that reference the owner."""
    session.execute(select(User.id).where(User.id == owner_id).with_for_update(key_share=True))


def reserve(
    session: Session,
    settings: Settings,
    *,
    owner_id: uuid.UUID,
    now: datetime,
    amount: Decimal,
    kind: str,
    provider: str,
    model_id: str,
    pricing_version: str,
    run_id: uuid.UUID | None = None,
    transcription_job_id: uuid.UUID | None = None,
) -> AIUsageLedger:
    lock_owner(session, owner_id)
    current = spend(session, owner_id, now)
    if amount > ZERO:
        if current.day_usd + amount > settings.daily_ai_budget_usd:
            raise BudgetExhausted(
                "Today's AI budget is used up. Saved chats, tasks and reminders still work.",
                details={
                    "period": "day",
                    "cap_usd": str(settings.daily_ai_budget_usd),
                    "committed_usd": str(current.day_usd),
                },
            )
        if current.month_usd + amount > settings.monthly_ai_budget_usd:
            raise BudgetExhausted(
                "This month's AI budget is used up. Saved chats, tasks and reminders still work.",
                details={
                    "period": "month",
                    "cap_usd": str(settings.monthly_ai_budget_usd),
                    "committed_usd": str(current.month_usd),
                },
            )
    row = AIUsageLedger(
        owner_id=owner_id,
        run_id=run_id,
        transcription_job_id=transcription_job_id,
        kind=kind,
        provider=provider,
        model_id=model_id,
        billing_day=now.date(),
        billing_month=now.strftime("%Y-%m"),
        reserved_usd=amount,
        pricing_version=pricing_version,
        usage_source="mock" if provider == "mock" else "reserved",
        state="reserved",
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    session.flush()
    return row


def settle(
    row: AIUsageLedger,
    now: datetime,
    *,
    actual: Decimal,
    source: str,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    audio_seconds: int | None = None,
) -> None:
    row.actual_usd = actual
    row.usage_source = "mock" if row.provider == "mock" else source
    row.input_tokens, row.output_tokens, row.audio_seconds = (
        input_tokens,
        output_tokens,
        audio_seconds,
    )
    row.state, row.updated_at = "settled", now


def release(row: AIUsageLedger, now: datetime) -> None:
    """Nothing billable happened (e.g. rejected before generation)."""
    row.actual_usd, row.state, row.updated_at = ZERO, "released", now
