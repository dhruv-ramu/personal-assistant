"""Persisted process heartbeats. API liveness says nothing about these."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from della.models import Heartbeat

COMPONENTS = ("scheduler", "worker", "ai-worker")


def beat(
    session: Session,
    component: str,
    instance_id: str,
    now: datetime,
    details: dict[str, Any] | None = None,
) -> None:
    stmt = insert(Heartbeat).values(
        component=component, instance_id=instance_id, last_tick_at=now, details_json=details or {}
    )
    session.execute(
        stmt.on_conflict_do_update(
            index_elements=["component"],
            set_={"instance_id": instance_id, "last_tick_at": now, "details_json": details or {}},
        )
    )


def status(session: Session, now: datetime, stale_after_seconds: int) -> dict[str, dict[str, Any]]:
    rows = {h.component: h for h in session.scalars(select(Heartbeat))}
    out: dict[str, dict[str, Any]] = {}
    for c in COMPONENTS:
        h = rows.get(c)
        if h is None:
            out[c] = {"status": "never_seen", "last_tick_at": None, "age_seconds": None}
            continue
        age = (now - h.last_tick_at).total_seconds()
        out[c] = {
            "status": "ok" if age <= stale_after_seconds else "stalled",
            "last_tick_at": h.last_tick_at.isoformat(),
            "age_seconds": round(age, 1),
        }
    return out
