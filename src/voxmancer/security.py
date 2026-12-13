"""API key generation and hashing (Argon2id)."""

from __future__ import annotations

import secrets

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

_hasher = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
)

SCOPES = frozenset({"read", "write", "admin", "metrics"})


def generate_key() -> tuple[str, str]:
    """Return ``(full_key, prefix)``. The full key is shown once and never stored."""
    prefix = "vox_" + secrets.token_hex(4)
    secret = secrets.token_urlsafe(32)
    return f"{prefix}_{secret}", prefix


def hash_key(full_key: str) -> str:
    return _hasher.hash(full_key)


def verify_key(full_key: str, stored_hash: str) -> bool:
    try:
        return _hasher.verify(stored_hash, full_key)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def parse_scopes(raw: str) -> frozenset[str]:
    scopes = {item.strip() for item in raw.split(",") if item.strip()}
    unknown = scopes - SCOPES
    if unknown:
        raise ValueError(f"unknown scopes: {', '.join(sorted(unknown))}")
    return frozenset(scopes)


def scopes_satisfy(granted: frozenset[str], required: str) -> bool:
    return "admin" in granted or required in granted
