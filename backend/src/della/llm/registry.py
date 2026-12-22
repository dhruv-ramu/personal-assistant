"""Model registry: capabilities and versioned prices. No model is ever chosen implicitly.

Prices are USD per million tokens from Anthropic's published table as cached on 2026-11-03
(`PRICING_VERSION`). They are *estimates for budgeting*, not billing truth: reconcile with the
provider console. Unknown model IDs are rejected unless declared in DELLA_MODEL_REGISTRY_OVERRIDES.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal

from della.config import Settings

PRICING_VERSION = "anthropic-2026-11-03"
MOCK_MODEL_ID = "della-mock-1"


@dataclass(frozen=True)
class ModelCapabilities:
    model_id: str
    provider: str
    vision: bool
    max_output_tokens: int
    input_usd_per_mtok: Decimal
    output_usd_per_mtok: Decimal
    pricing_version: str
    supports_effort: bool = True


def _claude(
    mid: str, inp: str, out: str, *, max_out: int = 128_000, effort: bool = True
) -> ModelCapabilities:
    return ModelCapabilities(
        mid, "anthropic", True, max_out, Decimal(inp), Decimal(out), PRICING_VERSION, effort
    )


KNOWN: dict[str, ModelCapabilities] = {
    m.model_id: m
    for m in (
        _claude("claude-opus-5-5", "4.00", "20.00"),
        _claude("claude-sonnet-5-5", "2.00", "10.00"),
        _claude("claude-haiku-5-5", "0.10", "0.50"),
        _claude("claude-fable-5-2", "8.00", "40.00"),
        _claude("claude-opus-5", "5.00", "25.00"),
        _claude("claude-sonnet-5", "2.00", "10.00"),
        _claude("claude-haiku-4-5", "1.00", "5.00", max_out=64_000, effort=False),
        ModelCapabilities(
            MOCK_MODEL_ID, "mock", True, 64_000, Decimal(0), Decimal(0), "mock", False
        ),
    )
}


class ModelNotSupported(Exception):
    def __init__(self, model_id: str) -> None:
        super().__init__(model_id)
        self.model_id = model_id


def lookup(model_id: str, settings: Settings) -> ModelCapabilities:
    if settings.model_registry_overrides:
        data = json.loads(settings.model_registry_overrides)
        if model_id in data:
            d = data[model_id]
            return ModelCapabilities(
                model_id,
                d.get("provider", "anthropic"),
                bool(d.get("vision", False)),
                int(d.get("max_output_tokens", 8192)),
                Decimal(str(d["input"])),
                Decimal(str(d["output"])),
                d.get("pricing_version", "owner-override"),
                bool(d.get("supports_effort", False)),
            )
    if model_id in KNOWN:
        return KNOWN[model_id]
    raise ModelNotSupported(model_id)


def estimate_usd(caps: ModelCapabilities, input_tokens: int, output_tokens: int) -> Decimal:
    cost = caps.input_usd_per_mtok * input_tokens + caps.output_usd_per_mtok * output_tokens
    return (cost / Decimal(1_000_000)).quantize(Decimal("0.000001"))
