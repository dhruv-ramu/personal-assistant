"""Resolve the configured chat provider and model lane, failing with typed, actionable errors."""

from __future__ import annotations

from typing import Literal

from della.config import Settings
from della.core.errors import AppError
from della.llm.chat import ChatProvider
from della.llm.registry import MOCK_MODEL_ID, ModelCapabilities, ModelNotSupported, lookup

Lane = Literal["fast", "balanced", "deep"]


class ProviderNotConfigured(AppError):
    status_code = 503
    code = "provider_not_configured"


class ModelCapabilityError(AppError):
    status_code = 422
    code = "model_capability_unsupported"


def resolve_model(settings: Settings, lane: Lane) -> ModelCapabilities:
    if settings.ai_provider == "disabled":
        raise ProviderNotConfigured(
            "AI chat is disabled on this server (DELLA_AI_PROVIDER=disabled)."
        )
    if settings.ai_provider == "mock":
        return lookup(MOCK_MODEL_ID, settings)
    if settings.anthropic_api_key is None or not settings.anthropic_api_key.get_secret_value():
        raise ProviderNotConfigured(
            "The AI provider is not configured: set ANTHROPIC_API_KEY on the server.",
            details={"setup": "docs/ai_provider_setup.md"},
        )
    model_id = {
        "fast": settings.model_lane_fast,
        "balanced": settings.model_lane_balanced,
        "deep": settings.model_lane_deep,
    }[lane]
    if not model_id:
        raise ProviderNotConfigured(
            f"No model is configured for the '{lane}' lane: set DELLA_MODEL_LANE_{lane.upper()}.",
            details={"lane": lane, "setup": "docs/ai_provider_setup.md"},
        )
    try:
        caps = lookup(model_id, settings)
    except ModelNotSupported as exc:
        raise ProviderNotConfigured(
            f"Model '{model_id}' is not in Della's registry; add it to "
            "DELLA_MODEL_REGISTRY_OVERRIDES with verified prices.",
            details={"lane": lane},
        ) from exc
    if caps.provider != settings.ai_provider:
        raise ProviderNotConfigured(
            f"Model '{model_id}' does not belong to provider '{settings.ai_provider}'."
        )
    return caps


def get_chat_provider(settings: Settings) -> ChatProvider:
    if settings.ai_provider == "mock":
        from della.llm.mock_chat import MockChatProvider

        return MockChatProvider()
    if settings.ai_provider == "anthropic" and settings.anthropic_api_key is not None:
        from della.llm.anthropic_chat import AnthropicChatProvider

        return AnthropicChatProvider(settings.anthropic_api_key.get_secret_value())
    raise ProviderNotConfigured("AI chat provider is not configured.")
