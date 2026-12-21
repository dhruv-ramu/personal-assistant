"""D5: deterministic mock model outputs validate against contracts and are labelled."""

from datetime import UTC, datetime

from della.llm.contracts import (
    MODEL_OUTPUT,
    ChatReply,
    Clarification,
    MemoryProposal,
    TaskProposal,
)
from della.llm.mock_adapter import MOCK_LABEL, MockModel
from della.llm.provider import ModelRequest

NOW = datetime(2027, 1, 5, 17, 0, tzinfo=UTC)


def ask(text: str) -> object:
    raw = MockModel().respond(ModelRequest(text=text, now=NOW, timezone="America/Los_Angeles"))
    out = MODEL_OUTPUT.validate_python(raw)
    assert out.text.startswith(MOCK_LABEL)
    return out


def test_task_proposal() -> None:
    out = ask("Remind me to submit the draft tomorrow at 6 PM.")
    assert isinstance(out, TaskProposal)
    assert out.title == "Submit the draft"
    assert out.due.kind == "datetime" and out.due.timezone == "America/Los_Angeles"
    assert out.due.at is not None
    assert out.due.at.astimezone(UTC) == datetime(2027, 1, 7, 2, 0, tzinfo=UTC)


def test_memory_proposal() -> None:
    out = ask("Remember the spare USB-C adapter is in my blue travel pouch")
    assert isinstance(out, MemoryProposal)
    assert out.kind == "spatial" and out.subject == "spare USB-C adapter"
    assert out.object == "in my blue travel pouch"


def test_ambiguous_deadline_asks_for_clarification() -> None:
    assert isinstance(ask("Remind me to call the bank sometime next week"), Clarification)


def test_plain_chat() -> None:
    assert isinstance(ask("What is due Friday?"), ChatReply)
