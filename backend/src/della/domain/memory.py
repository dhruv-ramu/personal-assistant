"""Memories and hybrid search (spec §11.4, ADR-0005).

* Every memory keeps provenance (source message / artifact, recorded, last confirmed, confidence).
* A correction never edits history: it creates a new memory and supersedes the old one.
* Delete is a redacting soft delete: text is erased (so it leaves the search index) while the row
  keeps the provenance chain intact.
* Search filters by owner and the caller's domains *before* ranking. Candidates come from Postgres
  full-text search over memories and extracted document text; an optional embedding retriever
  adds semantic candidates; lists are merged with reciprocal rank fusion (RRF), then weighted by
  source confidence and recency. No opaque LLM relevance score.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import func, literal_column, select
from sqlalchemy.orm import Session

from della.audit import log as audit
from della.core.errors import Conflict, NotFound, ValidationFailed
from della.domain.domains import DomainScope
from della.models import Artifact, ArtifactSegment, Memory, Message

KINDS = ("semantic", "episodic", "procedural", "prospective", "spatial", "decision")
CONFIDENCE_WEIGHT = {
    "user_confirmed": 1.0,
    "source_extracted": 0.85,
    "inferred": 0.6,
    "conflicted": 0.4,
    "outdated": 0.2,
}
RRF_K = 60
MAX_QUERY = 300


def _iso(d: datetime | None) -> str | None:
    return d.isoformat().replace("+00:00", "Z") if d else None


def serialize(
    m: Memory, scope: DomainScope, conversation_id: uuid.UUID | None = None
) -> dict[str, Any]:
    return {
        "id": str(m.id),
        "kind": m.kind,
        "subject": m.subject_text,
        "predicate": m.predicate,
        "object": m.object_text,
        "note": m.note,
        "domain": scope.slug_for(m.domain_id),
        "confidence": m.source_confidence,
        "source": {
            "message_id": str(m.source_message_id) if m.source_message_id else None,
            "conversation_id": str(conversation_id) if conversation_id else None,
            "artifact_id": str(m.evidence_artifact_id) if m.evidence_artifact_id else None,
        },
        "recorded_at": _iso(m.recorded_at),
        "last_confirmed_at": _iso(m.last_confirmed_at),
        "valid_to": _iso(m.valid_to),
        "superseded_by": str(m.superseded_by) if m.superseded_by else None,
        "is_current": m.valid_to is None and m.deleted_at is None,
    }


def _scoped(owner_id: uuid.UUID, scope: DomainScope) -> Any:
    return select(Memory).where(
        Memory.owner_id == owner_id, Memory.domain_id.in_(scope.ids), Memory.deleted_at.is_(None)
    )


def get(
    session: Session,
    owner_id: uuid.UUID,
    scope: DomainScope,
    memory_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> Memory:
    stmt = _scoped(owner_id, scope).where(Memory.id == memory_id)
    if for_update:
        stmt = stmt.with_for_update()
    m: Memory | None = session.scalar(stmt)
    if m is None:
        raise NotFound("Memory not found.")
    return m


def list_memories(
    session: Session,
    owner_id: uuid.UUID,
    scope: DomainScope,
    *,
    kind: str | None,
    include_history: bool,
    limit: int,
) -> list[Memory]:
    stmt = _scoped(owner_id, scope)
    if kind:
        stmt = stmt.where(Memory.kind == kind)
    if not include_history:
        stmt = stmt.where(Memory.valid_to.is_(None))
    return list(session.scalars(stmt.order_by(Memory.recorded_at.desc(), Memory.id).limit(limit)))


def _clean(text: str, field_name: str, max_len: int) -> str:
    text = " ".join(text.split())
    if not text:
        raise ValidationFailed(f"{field_name} must not be empty.", code="invalid_memory")
    if len(text) > max_len:
        raise ValidationFailed(f"{field_name} is too long.", code="invalid_memory")
    return text


def create(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    now: datetime,
    actor_id: str,
    domain: str,
    kind: str,
    subject: str,
    predicate: str,
    obj: str,
    note: str | None,
    source_message_id: uuid.UUID | None = None,
) -> Memory:
    if kind not in KINDS:
        raise ValidationFailed("Unknown memory kind.", code="invalid_memory")
    m = Memory(
        id=uuid.uuid4(),
        owner_id=owner_id,
        domain_id=scope.require(domain),
        kind=kind,
        subject_text=_clean(subject, "Subject", 300),
        predicate=_clean(predicate, "Predicate", 80),
        object_text=_clean(obj, "Value", 1000),
        note=(note or None) and note[:2000],
        source_message_id=source_message_id,
        recorded_at=now,
        valid_from=now,
        last_confirmed_at=now,
        source_confidence="user_confirmed",
    )
    session.add(m)
    session.flush()
    audit.record(
        session,
        now=now,
        action="memory.create",
        result_code="ok",
        owner_id=owner_id,
        actor_kind="device",
        actor_id=actor_id,
        object_kind="memory",
        object_id=m.id,
        metadata={"kind": kind, "domain": domain},
    )
    return m


def correct(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    now: datetime,
    actor_id: str,
    memory_id: uuid.UUID,
    subject: str | None,
    obj: str | None,
    note: str | None,
) -> Memory:
    old = get(session, owner_id, scope, memory_id, for_update=True)
    if old.valid_to is not None:
        raise Conflict(
            "This memory was already replaced.",
            code="memory_superseded",
            details={"superseded_by": str(old.superseded_by) if old.superseded_by else None},
        )
    new = Memory(
        id=uuid.uuid4(),
        owner_id=owner_id,
        domain_id=old.domain_id,
        kind=old.kind,
        subject_entity_id=old.subject_entity_id,
        subject_text=_clean(subject, "Subject", 300) if subject is not None else old.subject_text,
        predicate=old.predicate,
        object_text=_clean(obj, "Value", 1000) if obj is not None else old.object_text,
        note=note if note is not None else old.note,
        source_message_id=old.source_message_id,
        evidence_artifact_id=old.evidence_artifact_id,
        recorded_at=now,
        valid_from=now,
        last_confirmed_at=now,
        source_confidence="user_confirmed",
        classification=old.classification,
    )
    session.add(new)
    session.flush()
    old.valid_to, old.superseded_by, old.source_confidence = now, new.id, "outdated"
    audit.record(
        session,
        now=now,
        action="memory.correct",
        result_code="ok",
        owner_id=owner_id,
        actor_kind="device",
        actor_id=actor_id,
        object_kind="memory",
        object_id=new.id,
        metadata={"supersedes": str(old.id)},
    )
    return new


def confirm(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    now: datetime,
    memory_id: uuid.UUID,
) -> Memory:
    m = get(session, owner_id, scope, memory_id, for_update=True)
    if m.valid_to is not None:
        raise Conflict("This memory was replaced; confirm the newer one.", code="memory_superseded")
    m.last_confirmed_at = now
    if m.source_confidence in ("inferred", "conflicted", "source_extracted"):
        m.source_confidence = "user_confirmed"
    return m


def delete(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    now: datetime,
    actor_id: str,
    memory_id: uuid.UUID,
) -> None:
    m = get(session, owner_id, scope, memory_id, for_update=True)
    m.deleted_at = now
    m.valid_to = m.valid_to or now
    m.subject_text, m.object_text, m.note = "[deleted]", "[deleted]", None
    audit.record(
        session,
        now=now,
        action="memory.delete",
        result_code="ok",
        owner_id=owner_id,
        actor_kind="device",
        actor_id=actor_id,
        object_kind="memory",
        object_id=m.id,
    )


# --------------------------------------------------------------------------- search


class SemanticRetriever(Protocol):
    """Optional vector retriever. Returns (kind, id) keys ranked best-first."""

    name: str

    def rank(
        self, session: Session, owner_id: uuid.UUID, scope: DomainScope, query: str, limit: int
    ) -> list[tuple[str, uuid.UUID]]: ...


@dataclass
class Hit:
    kind: str  # memory | document
    id: uuid.UUID
    payload: dict[str, Any]
    weight: float = 1.0
    recorded_at: datetime | None = None
    ranks: dict[str, int] = field(default_factory=dict)


def rrf(
    lists: dict[str, Sequence[tuple[str, uuid.UUID]]], k: int = RRF_K
) -> dict[tuple[str, uuid.UUID], float]:
    scores: dict[tuple[str, uuid.UUID], float] = {}
    for ranked in lists.values():
        for rank, key in enumerate(ranked, start=1):
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
    return scores


def search(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    query: str,
    now: datetime,
    kinds: Sequence[str] = ("memory", "document"),
    limit: int = 20,
    semantic: SemanticRetriever | None = None,
    conversation_of: Callable[[uuid.UUID], uuid.UUID | None] | None = None,
) -> dict[str, Any]:
    q = " ".join(query.split())[:MAX_QUERY]
    if not q:
        raise ValidationFailed("Type something to search for.", code="empty_query")
    tsq = func.websearch_to_tsquery("english", q)
    hits: dict[tuple[str, uuid.UUID], Hit] = {}
    lexical: list[tuple[str, uuid.UUID]] = []
    if "memory" in kinds:
        rank = func.ts_rank_cd(Memory.search_tsv, tsq)
        rows = session.execute(
            _scoped(owner_id, scope)
            .add_columns(rank.label("r"))
            .where(Memory.valid_to.is_(None), Memory.search_tsv.op("@@")(tsq))
            .order_by(literal_column("r").desc(), Memory.recorded_at.desc())
            .limit(limit * 2)
        ).all()
        for m, _r in rows:
            key = ("memory", m.id)
            lexical.append(key)
            hits[key] = Hit(
                "memory",
                m.id,
                serialize(m, scope),
                CONFIDENCE_WEIGHT.get(m.source_confidence, 0.5),
                m.last_confirmed_at or m.recorded_at,
            )
    if "document" in kinds:
        rank = func.ts_rank_cd(ArtifactSegment.search_tsv, tsq)
        snippet = func.ts_headline(
            "english",
            ArtifactSegment.text,
            tsq,
            "MaxFragments=1,MaxWords=30,MinWords=8,StartSel=«,StopSel=»",
        )
        rows2 = session.execute(
            select(ArtifactSegment, Artifact, rank.label("r"), snippet.label("snip"))
            .join(Artifact, Artifact.id == ArtifactSegment.artifact_id)
            .where(
                Artifact.owner_id == owner_id,
                Artifact.domain_id.in_(scope.ids),
                Artifact.deleted_at.is_(None),
                ArtifactSegment.search_tsv.op("@@")(tsq),
            )
            .order_by(literal_column("r").desc(), ArtifactSegment.id)
            .limit(limit * 2)
        ).all()
        for seg, art, _r, snip in rows2:
            key = ("document", seg.id)
            lexical.append(key)
            hits[key] = Hit(
                "document",
                seg.id,
                {
                    "artifact_id": str(art.id),
                    "filename": art.filename,
                    "page": seg.page_number,
                    "snippet": snip,
                    "domain": scope.slug_for(art.domain_id),
                    "captured_at": _iso(art.captured_at),
                },
                CONFIDENCE_WEIGHT["source_extracted"],
                art.captured_at,
            )
    lists: dict[str, Sequence[tuple[str, uuid.UUID]]] = {"lexical": lexical}
    semantic_status = "not_configured"
    if semantic is not None:
        sem = [
            k
            for k in semantic.rank(session, owner_id, scope, q, limit * 2)
            if k in hits or k[0] == "memory"
        ]
        lists["semantic"] = sem
        semantic_status = semantic.name
        for key in sem:
            if key not in hits and key[0] == "memory":
                m = session.scalar(
                    _scoped(owner_id, scope).where(Memory.id == key[1], Memory.valid_to.is_(None))
                )
                if m is not None:
                    hits[key] = Hit(
                        "memory",
                        m.id,
                        serialize(m, scope),
                        CONFIDENCE_WEIGHT.get(m.source_confidence, 0.5),
                        m.last_confirmed_at or m.recorded_at,
                    )
    fused = rrf(lists)
    for name, ranked in lists.items():
        for i, key in enumerate(ranked, start=1):
            if key in hits:
                hits[key].ranks[name] = i

    def score(key: tuple[str, uuid.UUID]) -> float:
        h = hits[key]
        age_days = (now - h.recorded_at).days if h.recorded_at else 365
        recency = 1.0 / (1.0 + max(age_days, 0) / 180)  # gentle decay over months
        return fused.get(key, 0.0) * h.weight * (0.75 + 0.25 * recency)

    ordered = sorted((k for k in hits if k in fused), key=lambda k: (-score(k), str(k[1])))[:limit]
    results = []
    for key in ordered:
        h = hits[key]
        results.append(
            {
                "type": h.kind,
                "id": str(h.id),
                "score": round(score(key), 6),
                "matched_by": sorted(h.ranks),
                **({"memory": h.payload} if h.kind == "memory" else {"document": h.payload}),
            }
        )
    return {
        "query": q,
        "results": results,
        "retrievers": {"lexical": "postgres_fts", "semantic": semantic_status},
        "note": "Only your Della memories and uploaded documents are searched.",
    }


def relevant_for_chat(
    session: Session,
    *,
    owner_id: uuid.UUID,
    scope: DomainScope,
    text: str,
    now: datetime,
    limit: int = 5,
) -> list[Memory]:
    """Current memories that lexically match a chat message (OR of its words), for grounding."""
    words = [
        w for w in "".join(ch if ch.isalnum() else " " for ch in text.lower()).split() if len(w) > 2
    ]
    if not words:
        return []
    q = " or ".join(dict.fromkeys(words[:12]))
    tsq = func.websearch_to_tsquery("english", q)
    rank = func.ts_rank_cd(Memory.search_tsv, tsq)
    rows = session.execute(
        _scoped(owner_id, scope)
        .add_columns(rank.label("r"))
        .where(Memory.valid_to.is_(None), Memory.search_tsv.op("@@")(tsq))
        .order_by(literal_column("r").desc(), Memory.recorded_at.desc())
        .limit(limit)
    ).all()
    return [m for m, _ in rows]


def conversation_for_message(session: Session, message_id: uuid.UUID | None) -> uuid.UUID | None:
    if message_id is None:
        return None
    msg = session.get(Message, message_id)
    return msg.conversation_id if msg else None
