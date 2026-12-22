"""Model provider interface. Anthropic/OpenAI adapters arrive in Gate B behind this protocol."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol


@dataclass(frozen=True)
class ModelRequest:
    text: str
    now: datetime
    timezone: str


class ModelProvider(Protocol):
    name: str
    is_mock: bool

    def respond(self, request: ModelRequest) -> dict[str, Any]:
        """Return raw, *untrusted* JSON. The gateway validates it against llm.contracts."""
        ...


class ProviderNotConfigured(Exception):
    pass


def get_provider(name: str) -> ModelProvider:
    if name == "mock":
        from della.llm.mock_adapter import MockModel

        return MockModel()
    raise ProviderNotConfigured(f"model provider {name!r} is not configured (Gate B)")
