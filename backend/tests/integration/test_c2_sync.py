"""Gate C2: device read-sync feed with signed cursors and tombstones."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from della.models import AccessGrant, SecurityDomain
from tests.conftest import create_task, idem, new_code, pair


def changes(client, dev, after: str | None = None, limit: int = 200) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    params: dict[str, Any] = {"limit": limit}
    if after:
        params["after"] = after
    r = client.get("/v1/sync/changes", params=params, headers=dev.headers)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_initial_then_incremental_with_latest_state(client, device) -> None:
    t = create_task(client, device, title="First")
    first = changes(client, device)
    assert [(i["type"], i["object"]["title"]) for i in first["items"]] == [("task", "First")]
    client.patch(
        f"/v1/tasks/{t['id']}",
        json={"title": "Renamed"},
        headers={**device.headers, "If-Match": "1"},
    )
    client.post(
        "/v1/memories",
        json={
            "subject": "keys",
            "object": "bowl",
            "kind": "spatial",
            "predicate": "last_reported_location",
        },
        headers={**device.headers, **idem()},
    )
    nxt = changes(client, device, first["next_cursor"])
    got = {
        (i["type"], (i["object"] or {}).get("title") or (i["object"] or {}).get("subject"))
        for i in nxt["items"]
    }
    assert got == {("task", "Renamed"), ("memory", "keys")}
    assert nxt["has_more"] is False
    assert changes(client, device, nxt["next_cursor"])["items"] == []


def test_paging_and_delete_tombstones(client, device) -> None:
    for i in range(5):
        create_task(client, device, title=f"t{i}")
    p1 = changes(client, device, limit=2)
    assert len(p1["items"]) == 2 and p1["has_more"] is True
    seen = [i["id"] for i in p1["items"]]
    cur = p1["next_cursor"]
    while True:
        p = changes(client, device, cur, limit=2)
        seen += [i["id"] for i in p["items"]]
        cur = p["next_cursor"]
        if not p["has_more"]:
            break
    assert len(set(seen)) == 5
    m = client.post(
        "/v1/memories",
        json={"subject": "a", "object": "b", "kind": "semantic"},
        headers={**device.headers, **idem()},
    ).json()["data"]
    client.delete(f"/v1/memories/{m['id']}", headers=device.headers)
    last = changes(client, device, cur)
    tomb = [i for i in last["items"] if i["id"] == m["id"]]
    assert tomb and tomb[0]["deleted"] is True and tomb[0]["object"] is None


def test_revoked_domain_becomes_tombstone(client, device, factory) -> None:
    t = create_task(client, device, title="Consulting", security_domain="professional")
    cur = changes(client, device)["next_cursor"]
    with factory.begin() as s:
        dom = s.scalar(select(SecurityDomain).where(SecurityDomain.slug == "professional"))
        g = s.scalar(
            select(AccessGrant).where(
                AccessGrant.domain_id == dom.id,
                AccessGrant.device_id == uuid.UUID(device.device_id),
            )
        )
        g.revoked_at = g.granted_at
    # Any later change to that task must reach this device as a tombstone, never as content.
    from della.models import Task

    with factory.begin() as s:
        s.get(Task, uuid.UUID(t["id"])).title = "Consulting v2"
    items = changes(client, device, cur)["items"]
    assert items == [
        {"type": "task", "id": t["id"], "seq": items[0]["seq"], "deleted": True, "object": None}
    ]


def test_cursor_is_bound_to_device(client, device, factory, settings, clock) -> None:
    create_task(client, device)
    cur = changes(client, device)["next_cursor"]
    other = pair(client, new_code(factory, settings, clock), "Other")
    r = client.get("/v1/sync/changes", params={"after": cur}, headers=other.headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_cursor"
    r = client.get("/v1/sync/changes", params={"after": "garbage"}, headers=device.headers)
    assert r.status_code == 422
