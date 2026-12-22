"""Tasks list in true deadline order across pages (not only within a page)."""

from tests.conftest import create_task

LA = "America/Los_Angeles"


def _all_pages(client, device, view: str, limit: int) -> list[str]:
    titles: list[str] = []
    cursor = None
    for _ in range(20):
        q = f"/v1/tasks?view={view}&limit={limit}" + (f"&cursor={cursor}" if cursor else "")
        r = client.get(q, headers=device.headers).json()
        titles += [t["title"] for t in r["data"]]
        cursor = r["meta"].get("next_cursor")
        if not cursor:
            break
    return titles


def test_deadline_order_spans_pages(client, device) -> None:
    # Created in scrambled order so created_at paging would interleave them.
    specs = [
        ("No date B", {"kind": "none"}, 2),
        ("Fri 9am", {"kind": "datetime", "at": "2027-01-08T09:00:00-08:00", "timezone": LA}, 2),
        ("Wed (date only)", {"kind": "date", "on": "2027-01-06"}, 2),
        ("Wed 10am", {"kind": "datetime", "at": "2027-01-06T10:00:00-08:00", "timezone": LA}, 2),
        ("No date A high", {"kind": "none"}, 3),
        ("Thu 8am", {"kind": "datetime", "at": "2027-01-07T08:00:00-08:00", "timezone": LA}, 2),
        (
            "Wed 10am high",
            {"kind": "datetime", "at": "2027-01-06T10:00:00-08:00", "timezone": LA},
            3,
        ),
    ]
    for title, due, prio in specs:
        create_task(client, device, title=title, due=due, priority=prio)
    expected = [
        "Wed 10am high",  # same instant: higher priority first
        "Wed 10am",
        "Wed (date only)",  # date-only sorts at the end of that local day
        "Thu 8am",
        "Fri 9am",
        "No date A high",  # undated last, priority first
        "No date B",
    ]
    for limit in (1, 2, 3, 7):
        assert _all_pages(client, device, "all", limit) == expected


def test_bad_cursor_rejected(client, device) -> None:
    r = client.get("/v1/tasks?view=all&cursor=bm9wZQ==", headers=device.headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_cursor"
