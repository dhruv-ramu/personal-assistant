"""Device-bound refresh (threat model B11). At pairing a device may register a P-256 public key
(iPhone: Secure Enclave). From then on every refresh must carry a fresh ECDSA signature over
`della-refresh:<sha256(refresh_token)>:<unix_ts>`, so a copied refresh token is useless without
the key that never leaves the device. Devices paired without a key keep working (legacy)."""

from __future__ import annotations

import base64
import hashlib
from datetime import datetime

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from della.core.errors import Unauthorized, ValidationFailed

MAX_SKEW_SECONDS = 300


def parse_public_key(b64: str) -> tuple[str, str]:
    """Validate a base64 X9.63 uncompressed P-256 key. Returns (normalized b64, fingerprint)."""
    try:
        raw = base64.b64decode(b64, validate=True)
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
    except (ValueError, TypeError) as exc:
        raise ValidationFailed("Invalid device public key.", code="invalid_device_key") from exc
    return base64.b64encode(raw).decode(), hashlib.sha256(raw).hexdigest()[:32]


def message(refresh_token: str, ts: int) -> bytes:
    return f"della-refresh:{hashlib.sha256(refresh_token.encode()).hexdigest()}:{ts}".encode()


def verify(
    public_key_b64: str, refresh_token: str, ts: int | None, sig_b64: str | None, now: datetime
) -> None:
    if ts is None or not sig_b64:
        raise Unauthorized("This device must sign its refresh.", code="device_proof_required")
    if abs(now.timestamp() - ts) > MAX_SKEW_SECONDS:
        raise Unauthorized(
            "Device clock is too far off; check the time.", code="device_proof_stale"
        )
    try:
        key = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), base64.b64decode(public_key_b64)
        )
        key.verify(base64.b64decode(sig_b64), message(refresh_token, ts), ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, ValueError, TypeError) as exc:
        raise Unauthorized("Device signature did not verify.", code="device_proof_invalid") from exc
