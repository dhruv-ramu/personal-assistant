"""Credential primitives. High-entropy tokens are SHA-256 hashed; low-entropy pairing codes
are HMAC-SHA256'd with the server secret so a stolen DB alone cannot brute-force them offline."""

from __future__ import annotations

import hashlib
import hmac
import secrets

# Crockford-style alphabet without ambiguous characters (0/O, 1/I/L).
PAIRING_ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
PAIRING_CODE_LENGTH = 8  # 30^8 ~= 6.6e11 combinations; plus expiry, attempt caps and rate limits.


def generate_pairing_code() -> str:
    return "".join(secrets.choice(PAIRING_ALPHABET) for _ in range(PAIRING_CODE_LENGTH))


def normalize_pairing_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def hash_pairing_code(code: str, secret_key: str) -> str:
    return hmac.new(
        secret_key.encode(), normalize_pairing_code(code).encode(), hashlib.sha256
    ).hexdigest()


def generate_token(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(32)}"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
