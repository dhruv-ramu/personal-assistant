"""Contract tests: recorded Messages API SSE streams run through the real `anthropic` SDK via a
mock transport. No network, no key, no cost (B1-20, B1-21, B1-34). The live API is NOT exercised."""

from __future__ import annotations

import json
from typing import Any

import anthropic
import httpx2
import pytest

from della.llm.anthropic_chat import AnthropicChatProvider, build_params
from della.llm.chat import (
    ChatMessage,
    ChatRequest,
    ImagePart,
    ProposalCandidate,
    ProviderError,
    StreamFinished,
    TextDelta,
    TextPart,
    UsageUpdate,
)
from della.llm.registry import KNOWN


def sse_body(events: list[dict[str, Any]]) -> bytes:
    return b"".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in events)


def text_stream(
    text_chunks: list[str], *, tool: dict[str, Any] | None = None, stop: str = "end_turn"
) -> bytes:
    ev: list[dict[str, Any]] = [
        {
            "type": "message_start",
            "message": {
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-5-5",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {
                    "input_tokens": 321,
                    "output_tokens": 1,
                    "cache_read_input_tokens": 100,
                    "cache_creation_input_tokens": 0,
                },
            },
        },
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    ]
    ev += [
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": t}}
        for t in text_chunks
    ]
    ev.append({"type": "content_block_stop", "index": 0})
    if tool is not None:
        raw = json.dumps(tool)
        ev.append(
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "propose_task",
                    "input": {},
                },
            }
        )
        for i in range(0, len(raw), 15):
            ev.append(
                {
                    "type": "content_block_delta",
                    "index": 1,
                    "delta": {"type": "input_json_delta", "partial_json": raw[i : i + 15]},
                }
            )
        ev.append({"type": "content_block_stop", "index": 1})
    ev.append(
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop, "stop_sequence": None},
            "usage": {"output_tokens": 57},
        }
    )
    ev.append({"type": "message_stop"})
    return sse_body(ev)


def provider(handler) -> AnthropicChatProvider:
    client = anthropic.Anthropic(
        api_key="test-key",
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    return AnthropicChatProvider("test-key", client=client)


def request(**kw: Any) -> ChatRequest:
    return ChatRequest(
        model=KNOWN["claude-sonnet-5-5"],
        system="sys",
        messages=(ChatMessage("user", (TextPart("hi"),)),),
        max_output_tokens=512,
        **kw,
    )


def test_text_stream_normalized_with_usage() -> None:
    seen: dict[str, Any] = {}

    def handler(req: httpx2.Request) -> httpx2.Response:
        seen["body"] = json.loads(req.content)
        seen["headers"] = req.headers
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream", "request-id": "req_123"},
            content=text_stream(["Hel", "lo ", "there"]),
        )

    out = list(provider(handler).stream_chat(request()))
    assert [e.text for e in out if isinstance(e, TextDelta)] == ["Hel", "lo ", "there"]
    usage = next(e for e in out if isinstance(e, UsageUpdate))
    assert usage.input_tokens == 421 and usage.output_tokens == 57
    assert isinstance(out[-1], StreamFinished) and out[-1].stop_reason == "end_turn"
    assert seen["body"]["model"] == "claude-sonnet-5-5" and seen["body"]["stream"] is True
    assert seen["body"]["max_tokens"] == 512
    assert seen["body"]["tools"][0]["name"] == "propose_task"
    assert seen["body"]["tool_choice"] == {"type": "auto"}
    assert seen["headers"]["authorization"] == "Bearer test-key"


def test_tool_input_is_accumulated_not_streamed_as_text() -> None:
    tool = {
        "title": "Submit draft",
        "due_kind": "date",
        "due_value": "2027-02-01",
        "timezone": "America/Los_Angeles",
        "priority": 2,
        "confidence": "high",
    }

    def handler(req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=text_stream(["Sure."], tool=tool, stop="tool_use"),
        )

    out = list(provider(handler).stream_chat(request()))
    texts = "".join(e.text for e in out if isinstance(e, TextDelta))
    assert texts == "Sure." and "due_kind" not in texts
    prop = next(e for e in out if isinstance(e, ProposalCandidate))
    assert prop.payload == {"type": "task", **tool}


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (401, "provider_auth_failed", False),
        (403, "provider_permission_denied", False),
        (404, "model_not_found", False),
        (429, "provider_rate_limited", True),
        (400, "provider_rejected_request", False),
        (529, "provider_unavailable", True),
        (500, "provider_unavailable", True),
    ],
)
def test_http_errors_map_to_safe_typed_codes(status: int, code: str, retryable: bool) -> None:
    def handler(req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            status,
            json={
                "type": "error",
                "error": {"type": "x", "message": "internal provider detail sk-secret"},
            },
        )

    with pytest.raises(ProviderError) as e:
        list(provider(handler).stream_chat(request()))
    assert e.value.code == code and e.value.retryable is retryable
    assert "sk-secret" not in e.value.safe_message


def test_connection_failure_is_retryable() -> None:
    def handler(req: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("boom")

    with pytest.raises(ProviderError) as e:
        list(provider(handler).stream_chat(request()))
    assert e.value.code == "provider_unavailable" and e.value.retryable


def test_image_blocks_and_effort_param_shape() -> None:
    req = ChatRequest(
        model=KNOWN["claude-opus-5-5"],
        system="sys",
        messages=(ChatMessage("user", (ImagePart("image/png", "QUJD"), TextPart("what?"))),),
        max_output_tokens=10_000_000,
        effort="low",
        allow_task_proposals=False,
    )
    p = build_params(req)
    assert p["messages"][0]["content"][0] == {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"},
    }
    assert p["max_tokens"] == KNOWN["claude-opus-5-5"].max_output_tokens
    assert p["output_config"] == {"effort": "low"} and "tools" not in p
    assert p["system"][0]["cache_control"] == {"type": "ephemeral"}
    no_effort = build_params(
        ChatRequest(
            model=KNOWN["claude-haiku-4-5"],
            system="s",
            messages=req.messages,
            max_output_tokens=10,
            effort="low",
        )
    )
    assert "output_config" not in no_effort
