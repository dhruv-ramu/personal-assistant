"""Prompt 1 tests 1-4: anonymous denial, pairing failures, rotation, reuse, revocation."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from della.models import AuditLog
from tests.conftest import Paired, idem, new_code, pair


def _start(client: TestClient) -> str:
    r = client.post("/v1/auth/pair/start", json={"platform": "test", "device_name": "X"})
    return r.json()["data"]["challenge_id"]


def test_anonymous_cannot_read_chat_or_tasks(client: TestClient, device: Paired) -> None:
    for path in ("/v1/tasks", "/v1/chat/messages", "/v1/devices", "/v1/me", "/v1/integrations"):
        r = client.get(path)
        assert r.status_code == 401, path
        assert r.json()["error"]["code"] == "auth_required"
        assert r.headers["WWW-Authenticate"] == "Bearer"
    r = client.get("/v1/tasks", headers={"Authorization": "Bearer dat_forged-token-value-123"})
    assert r.status_code == 401
    r = client.post("/v1/tasks", json={"title": "x"}, headers=idem())
    assert r.status_code == 401


def test_invalid_code_fails(client: TestClient, owner_code: str) -> None:
    r = client.post(
        "/v1/auth/pair/complete", json={"challenge_id": _start(client), "code": "ZZZZZZZZ"}
    )
    assert r.status_code == 401 and r.json()["error"]["code"] == "pairing_failed"


def test_expired_code_fails(client: TestClient, owner_code: str, clock) -> None:
    clock.advance(timedelta(minutes=10, seconds=1))
    r = client.post(
        "/v1/auth/pair/complete", json={"challenge_id": _start(client), "code": owner_code}
    )
    assert r.status_code == 401


def test_reused_code_fails(client: TestClient, owner_code: str) -> None:
    pair(client, owner_code)
    r = client.post(
        "/v1/auth/pair/complete", json={"challenge_id": _start(client), "code": owner_code}
    )
    assert r.status_code == 401


def test_code_invalidated_after_repeated_wrong_guesses(client, owner_code, settings) -> None:
    settings.pairing_max_failures_per_window = 100  # isolate the per-code cap from rate limits
    for i in range(5):
        client.post(
            "/v1/auth/pair/complete", json={"challenge_id": _start(client), "code": f"WRONG{i:03d}"}
        )
    r = client.post(
        "/v1/auth/pair/complete", json={"challenge_id": _start(client), "code": owner_code}
    )
    assert r.status_code == 401


def test_pairing_rate_limited(client: TestClient, owner_code: str) -> None:
    statuses = []
    for i in range(6):
        r = client.post(
            "/v1/auth/pair/complete",
            json={"challenge_id": _start(client), "code": f"BADBAD{i:02d}"},
        )
        statuses.append(r.status_code)
    assert statuses[:5] == [401] * 5
    assert statuses[5] == 429
    assert (
        "Retry-After"
        in client.post(
            "/v1/auth/pair/complete", json={"challenge_id": _start(client), "code": owner_code}
        ).headers
    )


def test_refresh_rotation_invalidates_previous(client: TestClient, device: Paired) -> None:
    r = client.post("/v1/auth/refresh", json={"refresh_token": device.refresh})
    assert r.status_code == 200
    new = r.json()["data"]
    assert new["refresh_token"] != device.refresh
    # old access token died with the rotation; new one works
    assert client.get("/v1/tasks", headers=device.headers).status_code == 401
    assert (
        client.get(
            "/v1/tasks", headers={"Authorization": f"Bearer {new['access_token']}"}
        ).status_code
        == 200
    )


def test_refresh_reuse_revokes_family(client: TestClient, device: Paired, factory, clock) -> None:
    second = client.post("/v1/auth/refresh", json={"refresh_token": device.refresh}).json()["data"]
    clock.advance(timedelta(seconds=31))  # past the lost-response grace window
    r = client.post("/v1/auth/refresh", json={"refresh_token": device.refresh})  # replay old
    assert r.status_code == 401 and r.json()["error"]["code"] == "refresh_reuse"
    # the legitimate newer session is now revoked too
    assert (
        client.post("/v1/auth/refresh", json={"refresh_token": second["refresh_token"]}).status_code
        == 401
    )
    assert (
        client.get(
            "/v1/tasks", headers={"Authorization": f"Bearer {second['access_token']}"}
        ).status_code
        == 401
    )
    with factory() as s:
        codes = {
            a.result_code
            for a in s.scalars(select(AuditLog).where(AuditLog.action == "session.refresh"))
        }
    assert "reuse_detected" in codes


def test_access_token_expires(client: TestClient, device: Paired, clock) -> None:
    clock.advance(timedelta(minutes=16))
    r = client.get("/v1/tasks", headers=device.headers)
    assert r.status_code == 401 and r.json()["error"]["code"] == "token_expired"


def test_revoked_device_cannot_refresh_or_access(client, device, factory, settings, clock) -> None:
    other = pair(client, new_code(factory, settings, clock), name="Mac")
    r = client.delete(f"/v1/devices/{device.device_id}", headers=other.headers)
    assert r.status_code == 200
    assert client.get("/v1/tasks", headers=device.headers).status_code == 401
    r = client.post("/v1/auth/refresh", json={"refresh_token": device.refresh})
    assert r.status_code == 401
    assert client.get("/v1/tasks", headers=other.headers).status_code == 200


def test_logout_revokes_session(client: TestClient, device: Paired) -> None:
    assert client.post("/v1/auth/logout", headers=device.headers).status_code == 200
    assert client.get("/v1/tasks", headers=device.headers).status_code == 401
    assert (
        client.post("/v1/auth/refresh", json={"refresh_token": device.refresh}).status_code == 401
    )


def test_no_default_user_exists(client: TestClient) -> None:
    r = client.post(
        "/v1/auth/pair/complete", json={"challenge_id": _start(client), "code": "AAAAAAAA"}
    )
    assert r.status_code == 401


def test_b10_lost_refresh_response_can_be_retried_once(
    client: TestClient, device: Paired, factory, clock
) -> None:
    lost = client.post("/v1/auth/refresh", json={"refresh_token": device.refresh}).json()["data"]
    clock.advance(timedelta(seconds=5))
    retry = client.post("/v1/auth/refresh", json={"refresh_token": device.refresh})
    assert retry.status_code == 200  # same old token, response was "lost": not treated as theft
    new = retry.json()["data"]
    # Exactly one session survives: the never-received one is revoked, the retry's works.
    assert (
        client.get(
            "/v1/tasks", headers={"Authorization": f"Bearer {lost['access_token']}"}
        ).status_code
        == 401
    )
    assert (
        client.get(
            "/v1/tasks", headers={"Authorization": f"Bearer {new['access_token']}"}
        ).status_code
        == 200
    )
    # A second replay of the same old token is reuse: the whole family is revoked.
    again = client.post("/v1/auth/refresh", json={"refresh_token": device.refresh})
    assert again.status_code == 401 and again.json()["error"]["code"] == "refresh_reuse"
    assert (
        client.get(
            "/v1/tasks", headers={"Authorization": f"Bearer {new['access_token']}"}
        ).status_code
        == 401
    )
    with factory() as s:
        codes = [
            a.result_code
            for a in s.scalars(select(AuditLog).where(AuditLog.action == "session.refresh"))
        ]
    assert "retry_within_grace" in codes and "reuse_detected" in codes


def test_b10_no_grace_once_successor_was_used(client: TestClient, device: Paired) -> None:
    second = client.post("/v1/auth/refresh", json={"refresh_token": device.refresh}).json()["data"]
    client.post("/v1/auth/refresh", json={"refresh_token": second["refresh_token"]})
    r = client.post("/v1/auth/refresh", json={"refresh_token": device.refresh})
    assert r.status_code == 401 and r.json()["error"]["code"] == "refresh_reuse"


def _key_pair():  # type: ignore[no-untyped-def]
    import base64

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    priv = ec.generate_private_key(ec.SECP256R1())
    pub = priv.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return priv, base64.b64encode(pub).decode()


def _proof(priv, token: str, ts: int) -> dict:  # type: ignore[no-untyped-def]
    import base64

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec

    from della.auth.device_keys import message

    sig = priv.sign(message(token, ts), ec.ECDSA(hashes.SHA256()))
    return {"ts": ts, "sig": base64.b64encode(sig).decode()}


def test_b11_device_bound_refresh_requires_key_signature(
    client: TestClient, owner_code: str, clock, factory
) -> None:
    priv, pub = _key_pair()
    ch = client.post("/v1/auth/pair/start", json={"platform": "ios", "device_name": "Bound"})
    r = client.post(
        "/v1/auth/pair/complete",
        json={
            "challenge_id": ch.json()["data"]["challenge_id"],
            "code": owner_code,
            "public_key": pub,
        },
    )
    assert r.status_code == 201
    tok = r.json()["data"]["refresh_token"]
    now = int(clock.now().timestamp())
    # A copied refresh token without the device key gets nothing, and can't revoke the family.
    stolen = client.post("/v1/auth/refresh", json={"refresh_token": tok})
    assert stolen.status_code == 401 and stolen.json()["error"]["code"] == "device_proof_required"
    other_priv, _ = _key_pair()
    forged = client.post(
        "/v1/auth/refresh", json={"refresh_token": tok, "proof": _proof(other_priv, tok, now)}
    )
    assert forged.json()["error"]["code"] == "device_proof_invalid"
    stale = client.post(
        "/v1/auth/refresh", json={"refresh_token": tok, "proof": _proof(priv, tok, now - 3600)}
    )
    assert stale.json()["error"]["code"] == "device_proof_stale"
    ok = client.post(
        "/v1/auth/refresh", json={"refresh_token": tok, "proof": _proof(priv, tok, now)}
    )
    assert ok.status_code == 200
    with factory() as s:
        from della.models import Device

        d = s.scalar(select(Device).where(Device.friendly_name == "Bound"))
        assert d is not None and d.public_key == pub and len(d.public_key_fingerprint or "") == 32


def test_b11_invalid_public_key_rejected(client: TestClient, owner_code: str) -> None:
    ch = client.post("/v1/auth/pair/start", json={"platform": "ios", "device_name": "Bad key"})
    r = client.post(
        "/v1/auth/pair/complete",
        json={
            "challenge_id": ch.json()["data"]["challenge_id"],
            "code": owner_code,
            "public_key": "bm90LWEta2V5",
        },
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_device_key"
