"""AI usage and readiness. Never returns secrets."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter
from sqlalchemy import func, select

from della.api.deps import Auth, Ctx, envelope
from della.core.errors import AppError
from della.db import transaction
from della.llm import budget
from della.llm import transcription as tx
from della.llm.providers import resolve_model
from della.models import AIUsageLedger

router = APIRouter(prefix="/v1/ai", tags=["ai"])


@router.get("/usage")
def usage(p: Auth, ctx: Ctx, period: Literal["current_month"] = "current_month") -> Any:
    now = ctx.clock.now()
    month = now.strftime("%Y-%m")
    with transaction(ctx.factory) as s:
        spent = budget.spend(s, p.owner_id, now)
        rows = s.execute(
            select(
                AIUsageLedger.provider,
                AIUsageLedger.model_id,
                AIUsageLedger.kind,
                AIUsageLedger.state,
                AIUsageLedger.usage_source,
                func.count(),
                func.coalesce(func.sum(AIUsageLedger.reserved_usd), 0),
                func.coalesce(func.sum(AIUsageLedger.actual_usd), 0),
                func.coalesce(func.sum(AIUsageLedger.input_tokens), 0),
                func.coalesce(func.sum(AIUsageLedger.output_tokens), 0),
                func.max(AIUsageLedger.updated_at),
            )
            .where(AIUsageLedger.owner_id == p.owner_id, AIUsageLedger.billing_month == month)
            .group_by(
                AIUsageLedger.provider,
                AIUsageLedger.model_id,
                AIUsageLedger.kind,
                AIUsageLedger.state,
                AIUsageLedger.usage_source,
            )
        ).all()
    breakdown = [
        {
            "provider": r[0],
            "model": r[1],
            "kind": r[2],
            "state": r[3],
            "usage_source": r[4],
            "count": int(r[5]),
            "reserved_usd": str(r[6]),
            "actual_usd": str(r[7]),
            "input_tokens": int(r[8]),
            "output_tokens": int(r[9]),
        }
        for r in rows
    ]
    last = max((r[10] for r in rows if r[10] is not None), default=None)
    s_ = ctx.settings
    return envelope(
        {
            "period": month,
            "spent_or_reserved_today_usd": str(spent.day_usd),
            "spent_or_reserved_month_usd": str(spent.month_usd),
            "daily_cap_usd": str(s_.daily_ai_budget_usd),
            "monthly_cap_usd": str(s_.monthly_ai_budget_usd),
            "remaining_today_usd": str(max(Decimal(0), s_.daily_ai_budget_usd - spent.day_usd)),
            "remaining_month_usd": str(max(Decimal(0), s_.monthly_ai_budget_usd - spent.month_usd)),
            "breakdown": breakdown,
            "last_updated_at": last.isoformat() if last else None,
            "note": "Della's own estimate from token counts and a versioned price table. "
            "Your provider "
            "invoice is authoritative; set a hard spending limit in the provider console.",
        }
    )


@router.get("/status")
def status(p: Auth, ctx: Ctx) -> Any:
    s_ = ctx.settings

    def lane(name: Any) -> dict[str, Any]:
        try:
            caps = resolve_model(s_, name)
            return {
                "ready": True,
                "model": caps.model_id,
                "vision": caps.vision,
                "is_mock": caps.provider == "mock",
            }
        except AppError as exc:
            return {"ready": False, "code": exc.code, "message": exc.message}

    try:
        tx.configured(s_)
        transcription: dict[str, Any] = {
            "ready": True,
            "provider": s_.transcription_provider,
            "is_mock": s_.transcription_provider == "mock",
        }
    except AppError as exc:
        transcription = {"ready": False, "code": exc.code, "message": exc.message}
    with transaction(ctx.factory) as s:
        spent = budget.spend(s, p.owner_id, ctx.clock.now())
    return envelope(
        {
            "provider": s_.ai_provider,
            "lanes": {"fast": lane("fast"), "balanced": lane("balanced"), "deep": lane("deep")},
            "features": {"pdf_text": {"ready": True, "ocr": False}, "transcription": transcription},
            "budget": {
                "remaining_today_usd": str(max(Decimal(0), s_.daily_ai_budget_usd - spent.day_usd)),
                "remaining_month_usd": str(
                    max(Decimal(0), s_.monthly_ai_budget_usd - spent.month_usd)
                ),
            },
            "limits": {
                "max_attachments_per_turn": s_.max_attachments_per_turn,
                "image_mb": s_.max_image_mb,
                "audio_mb": s_.max_audio_mb,
                "audio_minutes": s_.max_audio_seconds // 60,
                "pdf_mb": s_.max_pdf_mb,
                "pdf_pages": s_.max_pdf_pages,
                "text_chars": 20000,
            },
        }
    )
