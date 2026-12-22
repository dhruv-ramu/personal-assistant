"""Home time zone follows the owner's device (wherever they are) unless they turn that off."""

from tests.conftest import idem


def set_tz(client, device, **body):
    return client.patch("/v1/me/timezone", json=body, headers={**device.headers, **idem()})


def settings_rev(client, device) -> int:
    return client.get("/v1/settings/notifications", headers=device.headers).json()["data"][
        "schedule_revision"
    ]


def test_home_follows_device_by_default_and_replans(client, device) -> None:
    me = client.get("/v1/me", headers=device.headers).json()["data"]
    assert me["timezone_follows_device"] is True
    rev = settings_rev(client, device)
    r = set_tz(client, device, timezone="Asia/Kolkata")
    assert r.status_code == 200, r.text
    assert r.json()["data"]["home_timezone"] == "Asia/Kolkata"
    me = client.get("/v1/me", headers=device.headers).json()["data"]
    assert me["home_timezone"] == me["current_timezone"] == "Asia/Kolkata"
    assert settings_rev(client, device) > rev  # reminder schedule re-planned for the new zone
    # Reporting the same zone again changes nothing.
    rev2 = settings_rev(client, device)
    assert set_tz(client, device, timezone="Asia/Kolkata").json()["data"]["replanned_tasks"] == 0
    assert settings_rev(client, device) == rev2
    # Quiet hours that follow the home zone follow along.
    q = client.get("/v1/settings/notifications", headers=device.headers).json()["data"]
    assert q["quiet_hours"]["timezone"] == "Asia/Kolkata"


def test_follow_off_keeps_home_and_tracks_current(client, device) -> None:
    set_tz(client, device, timezone="Asia/Kolkata")
    r = set_tz(client, device, timezone="Europe/London", follow_device=False)
    d = r.json()["data"]
    assert d["home_timezone"] == "Asia/Kolkata" and d["current_timezone"] == "Europe/London"
    assert d["timezone_follows_device"] is False
    # Owner picks a home zone explicitly while not following.
    d = set_tz(client, device, timezone="Europe/London", home_timezone="America/New_York").json()[
        "data"
    ]
    assert d["home_timezone"] == "America/New_York"
    # Turning follow back on snaps home to the device zone.
    d = set_tz(client, device, timezone="Europe/London", follow_device=True).json()["data"]
    assert d["home_timezone"] == "Europe/London"


def test_invalid_zone_rejected_and_auth_required(client, device) -> None:
    assert set_tz(client, device, timezone="Mars/Olympus").status_code == 422
    assert client.patch("/v1/me/timezone", json={"timezone": "UTC"}).status_code == 401
