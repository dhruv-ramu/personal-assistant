"""Gate C1: memories (provenance, correction, delete), hybrid search, chat grounding."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from della.domain import memory as svc
from della.jobs.runner import run_worker_once
from della.llm import mock_chat
from della.llm.chat import StreamFinished, TextDelta
from della.models import AccessGrant, AuditLog, SecurityDomain
from tests.conftest import Paired, idem, new_code, pair
from tests.media_fixtures import pdf_with_pages


def mem(client, dev: Paired, **body: Any) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    body.setdefault("kind", "spatial")
    body.setdefault("predicate", "last_reported_location")
    r = client.post("/v1/memories", json=body, headers={**dev.headers, **idem()})
    assert r.status_code == 201, r.text
    return r.json()["data"]


def search(client, dev, q: str, types: str = "memory,document") -> list[dict[str, Any]]:  # type: ignore[no-untyped-def]
    r = client.get("/v1/memories/search", params={"q": q, "types": types}, headers=dev.headers)
    assert r.status_code == 200, r.text
    return r.json()["data"]["results"]


def test_create_search_correct_keeps_history(client, device, factory) -> None:
    m = mem(client, device, subject="passport", object="top drawer of the desk")
    mem(client, device, subject="bike lock key", object="hook by the door")
    hits = search(client, device, "where is my passport")
    assert [h["memory"]["subject"] for h in hits] == ["passport"]
    assert (
        hits[0]["matched_by"] == ["lexical"] and hits[0]["memory"]["confidence"] == "user_confirmed"
    )
    fixed = client.post(
        f"/v1/memories/{m['id']}/correct",
        json={"object": "safe in the closet"},
        headers=device.headers,
    ).json()["data"]
    assert fixed["object"] == "safe in the closet" and fixed["is_current"]
    old = client.get(f"/v1/memories/{m['id']}", headers=device.headers).json()["data"]
    assert (
        old["superseded_by"] == fixed["id"]
        and old["confidence"] == "outdated"
        and not old["is_current"]
    )
    # Search shows only the current fact; history is still listable.
    assert [h["memory"]["object"] for h in search(client, device, "passport")] == [
        "safe in the closet"
    ]
    hist = client.get("/v1/memories?include_history=true", headers=device.headers).json()["data"]
    assert {x["object"] for x in hist} >= {"top drawer of the desk", "safe in the closet"}
    again = client.post(
        f"/v1/memories/{m['id']}/correct", json={"object": "x"}, headers=device.headers
    )
    assert again.status_code == 409 and again.json()["error"]["code"] == "memory_superseded"
    with factory() as s:
        acts = [
            a.action for a in s.scalars(select(AuditLog).where(AuditLog.action.like("memory.%")))
        ]
    assert acts.count("memory.create") == 2 and "memory.correct" in acts


def test_delete_redacts_and_leaves_index(client, device) -> None:
    m = mem(client, device, subject="spare key", object="under the blue pot")
    assert client.delete(f"/v1/memories/{m['id']}", headers=device.headers).status_code == 200
    assert search(client, device, "blue pot") == []
    assert client.get(f"/v1/memories/{m['id']}", headers=device.headers).status_code == 404


def test_domain_filter_applies_before_ranking(client, device, factory, settings, clock) -> None:
    mem(
        client,
        device,
        subject="client contract",
        object="signed copy in the work drive",
        security_domain="professional",
    )
    mem(client, device, subject="contract for the gym", object="email from November")
    other = pair(client, new_code(factory, settings, clock), "Other device")
    with factory.begin() as s:
        dom = s.scalar(select(SecurityDomain).where(SecurityDomain.slug == "professional"))
        g = s.scalar(
            select(AccessGrant).where(
                AccessGrant.domain_id == dom.id, AccessGrant.device_id == uuid.UUID(other.device_id)
            )
        )
        g.revoked_at = g.granted_at
    assert {h["memory"]["subject"] for h in search(client, device, "contract")} == {
        "client contract",
        "contract for the gym",
    }
    assert [h["memory"]["subject"] for h in search(client, other, "contract")] == [
        "contract for the gym"
    ]


def test_documents_are_searchable_with_page_snippets(
    client, device, factory, settings, clock
) -> None:
    pdf = pdf_with_pages(["Introduction", "The warranty lasts 24 months from purchase", "Appendix"])
    r = client.post(
        "/v1/artifacts/uploads",
        params={"filename": "manual.pdf"},
        content=pdf,
        headers={**device.headers, **idem()},
    )
    assert r.status_code in (200, 201), r.text
    run_worker_once(factory, settings, clock.now, "w", queue_name="ai")
    hits = search(client, device, "warranty months")
    assert hits and hits[0]["type"] == "document"
    d = hits[0]["document"]
    assert d["filename"] == "manual.pdf" and d["page"] == 2 and "«warranty»" in d["snippet"].lower()


def test_chat_gets_relevant_memories_from_its_domain_only(
    client, device, factory, settings, clock, monkeypatch
) -> None:
    mem(client, device, subject="wifi password", predicate="stored_in", object="the router sticker")
    mem(
        client,
        device,
        subject="wifi password at office",
        predicate="stored_in",
        object="IT portal",
        security_domain="professional",
    )
    captured: list[Any] = []

    def stream_chat(self, request):  # type: ignore[no-untyped-def]
        captured.append(request)
        yield TextDelta("ok")
        yield StreamFinished("end_turn")

    monkeypatch.setattr(mock_chat.MockChatProvider, "stream_chat", stream_chat)
    cid = uuid.uuid4()
    client.post(
        "/v1/chat/turns",
        json={"client_event_id": str(cid), "text": "where is the wifi password?"},
        headers={**device.headers, "Idempotency-Key": f"t:{cid}"},
    )
    run_worker_once(factory, settings, clock.now, "ai", queue_name="ai")
    parts = [p.text for p in captured[0].messages[-1].parts if hasattr(p, "text")]
    block = next(p for p in parts if p.startswith("[saved memories"))
    assert "router sticker" in block and "IT portal" not in block
    assert parts[-1] == "where is the wifi password?"  # owner text stays last and unmodified
    assert captured[0].system.startswith("You are Della")  # memories never enter the system prompt


def test_rrf_merges_lexical_and_semantic() -> None:
    a, b, c = (("memory", uuid.UUID(int=i)) for i in (1, 2, 3))
    fused = svc.rrf({"lexical": [a, b], "semantic": [b, c]})
    assert max(fused, key=fused.get) == b  # in both lists
    assert fused[a] > fused[c]  # earlier rank wins ties across single lists equally weighted


def test_search_rejects_empty_query(client, device) -> None:
    r = client.get("/v1/memories/search", params={"q": "   "}, headers=device.headers)
    assert r.status_code == 422
