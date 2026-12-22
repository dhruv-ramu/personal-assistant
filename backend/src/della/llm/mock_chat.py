"""Deterministic streaming mock. Output is always labelled; usage is reported as zero cost."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

from della.llm.chat import (
    ChatRequest,
    ImagePart,
    ProposalCandidate,
    ProviderEvent,
    StreamFinished,
    TextDelta,
    TextPart,
    UsageUpdate,
)
from della.llm.mock_adapter import MOCK_LABEL, MockModel
from della.llm.provider import ModelRequest

CHUNK = 12


class MockChatProvider:
    name = "mock"
    is_mock = True

    def __init__(self, now: datetime | None = None) -> None:
        self._now = now

    def stream_chat(self, request: ChatRequest) -> Iterator[ProviderEvent]:
        last = request.messages[-1]
        texts = [p.text for p in last.parts if isinstance(p, TextPart)]
        text = (texts[-1] if texts else "").strip()  # the owner's message (context prefix skipped)
        images = sum(1 for p in last.parts if isinstance(p, ImagePart))
        now = request.now or self._now or datetime.now(UTC)
        out = MockModel().respond(
            ModelRequest(
                text=text.split("\n\n[attachments]")[0], now=now, timezone=request.timezone
            )
        )
        reply = out["text"]
        if images:
            reply += f" (I received {images} image(s) but the mock model cannot see images.)"
        if "<document" in text:
            reply += " (A document was attached; the mock model does not read it.)"
        for i in range(0, len(reply), CHUNK):
            yield TextDelta(reply[i : i + CHUNK])
        if out["type"] == "task_proposal" and request.allow_task_proposals:
            due = out["due"]
            yield ProposalCandidate(
                {
                    "type": "task",
                    "title": out["title"],
                    "due_kind": due["kind"],
                    "due_value": due.get("at") or due.get("on"),
                    "timezone": due.get("timezone"),
                    "priority": out["priority"],
                    "due_source_text": out.get("due_source_text"),
                    "confidence": "high",
                }
            )
        if out["type"] == "memory_proposal":
            yield ProposalCandidate(
                {
                    "type": "memory",
                    "kind": out["kind"],
                    "subject": out["subject"],
                    "predicate": out["predicate"],
                    "object": out["object"],
                }
            )
        yield UsageUpdate(input_tokens=len(text) // 4, output_tokens=len(reply) // 4)
        yield StreamFinished("end_turn")


__all__ = ["MOCK_LABEL", "MockChatProvider"]
