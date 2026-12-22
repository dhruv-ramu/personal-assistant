"""Device read-sync (spec §8.3): `GET /v1/sync/changes?after=<cursor>`.

The cursor is opaque, HMAC-signed and bound to owner + device, so it can't be forged or replayed
by another device. Each page returns the *current* state of every entity that changed after the
cursor (latest change wins), or a tombstone when the entity was deleted **or is no longer visible
to this device** (e.g. a domain grant was revoked), so cached restricted data is purged.
Writes still go through the normal idempotent endpoints / the app's action queue."""

from __future__ import annotations

import base64
import hashlib
import hmac
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from della.core.errors import ValidationFailed
from della.domain import memory as memory_svc
from della.domain import tasks as task_svc
from della.domain.domains import DomainScope
from della.models import ChangeLog, DailyPlan, Memory, Task
from della.reminders.service import reminder_summaries

MAX_PAGE = 500


def _sign(secret: str, owner_id: uuid.UUID, device_id: uuid.UUID, seq: int) -> str:
    msg = f"{owner_id}:{device_id}:{seq}".encode()
    mac = hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()[:24]
    return base64.urlsafe_b64encode(f"{seq}.{mac}".encode()).decode().rstrip("=")


def parse_cursor(secret: str, owner_id: uuid.UUID, device_id: uuid.UUID, cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        seq_s, _mac = raw.split(".", 1)
        seq = int(seq_s)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValidationFailed("Invalid sync cursor.", code="invalid_cursor") from exc
    if not hmac.compare_digest(_sign(secret, owner_id, device_id, seq), cursor.rstrip("=")):
        raise ValidationFailed("Sync cursor belongs to another device.", code="invalid_cursor")
    return seq


def changes(
    session: Session,
    *,
    secret: str,
    owner_id: uuid.UUID,
    device_id: uuid.UUID,
    scope: DomainScope,
    now: datetime,
    home_tz: str,
    cursor: str | None,
    limit: int,
) -> dict[str, Any]:
    after = parse_cursor(secret, owner_id, device_id, cursor)
    limit = max(1, min(limit, MAX_PAGE))
    rows = session.execute(
        select(ChangeLog.seq, ChangeLog.entity_type, ChangeLog.entity_id)
        .where(ChangeLog.owner_id == owner_id, ChangeLog.seq > after)
        .order_by(ChangeLog.seq)
        .limit(limit)
    ).all()
    last_seq = rows[-1].seq if rows else after
    latest: dict[tuple[str, uuid.UUID], int] = {}
    for seq, etype, eid in rows:
        latest[(etype, eid)] = seq  # later changes in the page win
    ids = {t: [eid for (et, eid) in latest if et == t] for t in ("task", "memory", "plan")}

    tasks = (
        {
            t.id: t
            for t in session.scalars(
                select(Task).where(
                    Task.id.in_(ids["task"]),
                    Task.owner_id == owner_id,
                    Task.domain_id.in_(scope.ids),
                    Task.deleted_at.is_(None),
                )
            )
        }
        if ids["task"]
        else {}
    )
    mems = (
        {
            m.id: m
            for m in session.scalars(
                select(Memory).where(
                    Memory.id.in_(ids["memory"]),
                    Memory.owner_id == owner_id,
                    Memory.domain_id.in_(scope.ids),
                    Memory.deleted_at.is_(None),
                )
            )
        }
        if ids["memory"]
        else {}
    )
    plans = (
        {
            p.id: p
            for p in session.scalars(
                select(DailyPlan).where(
                    DailyPlan.id.in_(ids["plan"]), DailyPlan.owner_id == owner_id
                )
            )
        }
        if ids["plan"]
        else {}
    )
    sums = reminder_summaries(session, list(tasks.values()), now)

    items: list[dict[str, Any]] = []
    for (etype, eid), seq in sorted(latest.items(), key=lambda kv: kv[1]):
        obj: dict[str, Any] | None = None
        if etype == "task" and eid in tasks:
            obj = {
                **task_svc.serialize(tasks[eid], scope, now, home_tz),
                "reminder_summary": sums[eid],
            }
        elif etype == "memory" and eid in mems:
            obj = memory_svc.serialize(mems[eid], scope)
        elif etype == "plan" and eid in plans:
            p = plans[eid]
            # Plans list task ids only; ids outside this device's scope are dropped.
            obj = {
                "id": str(p.id),
                "date": p.plan_date.isoformat(),
                "task_ids": [
                    i
                    for i in p.task_ids
                    if uuid.UUID(i) in tasks or _visible_task(session, owner_id, scope, i)
                ],
                "reviewed_at": p.reviewed_at.isoformat() if p.reviewed_at else None,
                "version": p.version,
            }
        items.append(
            {"type": etype, "id": str(eid), "seq": seq, "deleted": obj is None, "object": obj}
        )
    head = (
        session.scalar(select(func.max(ChangeLog.seq)).where(ChangeLog.owner_id == owner_id)) or 0
    )
    return {
        "items": items,
        "next_cursor": _sign(secret, owner_id, device_id, last_seq),
        "has_more": last_seq < head,
        "server_time": now.isoformat().replace("+00:00", "Z"),
    }


def _visible_task(session: Session, owner_id: uuid.UUID, scope: DomainScope, task_id: str) -> bool:
    return (
        session.scalar(
            select(func.count())
            .select_from(Task)
            .where(
                Task.id == uuid.UUID(task_id),
                Task.owner_id == owner_id,
                Task.domain_id.in_(scope.ids),
                Task.deleted_at.is_(None),
            )
        )
        == 1
    )
