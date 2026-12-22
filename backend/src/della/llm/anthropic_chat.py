"""Anthropic Messages API adapter (official `anthropic` SDK, streaming).

Normalizes the SDK stream into della.llm.chat events:
  text deltas            -> TextDelta (incremental spans)
  propose_task tool_use  -> ProposalCandidate (input accumulated, never shown as text)
  final usage            -> UsageUpdate
  stop                   -> StreamFinished(stop_reason)
SDK exceptions map to ProviderError with safe codes; raw provider bodies are never surfaced.

NOT VERIFIED against the live API in this repository (no key configured); covered by contract
tests that feed recorded SSE fixtures through the real SDK via a mock transport.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import anthropic

from della.llm.chat import (
    PROPOSE_TASK_TOOL,
    PROPOSE_TASK_UPDATE_TOOL,
    ChatMessage,
    ChatRequest,
    ImagePart,
    ProposalCandidate,
    ProviderError,
    ProviderEvent,
    StreamFinished,
    TextDelta,
    UsageUpdate,
)


def _content(msg: ChatMessage) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for p in msg.parts:
        if isinstance(p, ImagePart):
            blocks.append(
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": p.media_type, "data": p.data_b64},
                }
            )
        else:
            blocks.append({"type": "text", "text": p.text})
    return blocks


def build_params(request: ChatRequest) -> dict[str, Any]:
    params: dict[str, Any] = {
        "model": request.model.model_id,
        "max_tokens": min(request.max_output_tokens, request.model.max_output_tokens),
        "system": [
            {"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}
        ],
        "messages": [{"role": m.role, "content": _content(m)} for m in request.messages],
    }
    if request.allow_task_proposals:
        params["tools"] = [PROPOSE_TASK_TOOL, PROPOSE_TASK_UPDATE_TOOL]
        params["tool_choice"] = {"type": "auto"}
    if request.effort and request.model.supports_effort:
        params["output_config"] = {"effort": request.effort}
    return params


class AnthropicChatProvider:
    name = "anthropic"
    is_mock = False

    def __init__(
        self,
        api_key: str,
        *,
        client: anthropic.Anthropic | None = None,
        timeout_seconds: float = 120.0,
    ) -> None:
        # max_retries=1: the SDK only retries failures that happen before generation starts
        # (connection errors, 408/409/429/5xx), which are not billed.
        self._client = client or anthropic.Anthropic(
            api_key=api_key, max_retries=1, timeout=timeout_seconds
        )

    def stream_chat(self, request: ChatRequest) -> Iterator[ProviderEvent]:
        params = build_params(request)
        tool_json: dict[int, list[str]] = {}
        tool_names: dict[int, str] = {}
        try:
            with self._client.messages.stream(**params) as stream:
                for event in stream:
                    if event.type == "content_block_start":
                        block = event.content_block
                        if block.type == "tool_use":
                            tool_names[event.index] = block.name
                            tool_json[event.index] = []
                    elif event.type == "content_block_delta":
                        delta = event.delta
                        if delta.type == "text_delta" and delta.text:
                            yield TextDelta(delta.text)
                        elif delta.type == "input_json_delta":
                            tool_json.setdefault(event.index, []).append(delta.partial_json)
                final = stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise ProviderError(
                "provider_auth_failed",
                "The AI provider rejected the server's API key.",
                retryable=False,
            ) from exc
        except anthropic.PermissionDeniedError as exc:
            raise ProviderError(
                "provider_permission_denied",
                "The AI provider account lacks access to this model.",
                retryable=False,
            ) from exc
        except anthropic.NotFoundError as exc:
            raise ProviderError(
                "model_not_found", "The configured model was not found.", retryable=False
            ) from exc
        except anthropic.RateLimitError as exc:
            raise ProviderError(
                "provider_rate_limited",
                "The AI provider is rate limiting requests. Try again shortly.",
                retryable=True,
            ) from exc
        except anthropic.BadRequestError as exc:
            raise ProviderError(
                "provider_rejected_request",
                "The AI provider rejected this request (for example an unsupported input).",
                retryable=False,
            ) from exc
        except anthropic.APITimeoutError as exc:
            raise ProviderError(
                "provider_timeout", "The AI provider timed out.", retryable=True
            ) from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError(
                "provider_unavailable", "Could not reach the AI provider.", retryable=True
            ) from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(
                "provider_unavailable",
                f"The AI provider returned an error ({exc.status_code}).",
                retryable=exc.status_code >= 500,
            ) from exc
        except ValueError as exc:  # SDK could not parse a streamed tool input
            raise ProviderError(
                "provider_malformed_stream",
                "The AI provider sent a malformed response.",
                retryable=True,
            ) from exc

        for idx, name in tool_names.items():
            kinds = {"propose_task": "task", "propose_task_update": "task_update"}
            if name not in kinds or final.stop_reason == "max_tokens":
                continue
            try:
                payload = json.loads("".join(tool_json.get(idx, [])) or "{}")
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                yield ProposalCandidate({**payload, "type": kinds[name]})
        usage = final.usage
        yield UsageUpdate(
            input_tokens=int(usage.input_tokens or 0)
            + int(getattr(usage, "cache_read_input_tokens", 0) or 0)
            + int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
            output_tokens=int(usage.output_tokens or 0),
        )
        yield StreamFinished(
            str(final.stop_reason or "end_turn"),
            provider_request_id=getattr(final, "_request_id", None) or getattr(final, "id", None),
        )
