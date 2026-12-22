"""B8: the eval corpus scored against the deterministic mock model (free, every run)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from della.evals import load_cases, score
from della.llm import proposals as proposal_validator
from della.llm.chat import ChatMessage, ChatRequest, ProposalCandidate, TextDelta, TextPart
from della.llm.mock_chat import MockChatProvider
from della.llm.registry import KNOWN

DATA = load_cases()
NOW = datetime(2027, 1, 5, 17, 0, tzinfo=UTC)  # 09:00 Los Angeles


@pytest.mark.parametrize("case", [c for c in DATA["cases"] if c["mock"]], ids=lambda c: c["id"])
def test_mock_model_passes_eval_case(case) -> None:  # type: ignore[no-untyped-def]
    req = ChatRequest(
        model=next(iter(KNOWN.values())),
        system="",
        messages=(ChatMessage("user", (TextPart(case["text"]),)),),
        max_output_tokens=256,
        timezone=DATA["timezone"],
        now=NOW,
    )
    reply, proposal = "", None
    for ev in MockChatProvider().stream_chat(req):
        if isinstance(ev, TextDelta):
            reply += ev.text
        elif isinstance(ev, ProposalCandidate):
            proposal = proposal_validator.validate(ev.payload, reply)
    out = score(case, proposal, reply, NOW, DATA["timezone"])
    assert out.passed, out.detail


def test_corpus_is_well_formed() -> None:
    ids = [c["id"] for c in DATA["cases"]]
    assert len(ids) == len(set(ids)) >= 10
    kinds = {c["expect"]["kind"] for c in DATA["cases"]}
    assert {"proposal", "clarification", "no_task"} <= kinds
