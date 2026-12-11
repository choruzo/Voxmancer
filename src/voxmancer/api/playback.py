"""Short-lived, single-job playback tokens (M3-R01, ADR 0014).

An ``<audio>`` element cannot send ``Authorization`` headers, so the browser is
given a short-lived URL it can stream with HTTP Range. The URL carries a random
playback token, never the API key:

* 256 bits from ``secrets.token_urlsafe`` — unguessable;
* scoped to one job id and read-only audio;
* valid for ``PLAYBACK_TOKEN_TTL_S`` seconds, enforced server-side;
* stored only as a SHA-256 digest in memory, compared with
  ``hmac.compare_digest``; never written to logs or to the database.

Only the API process issues and resolves tokens; the instance lock guarantees a
single scheduler per data directory, so an in-process store is sufficient and
restarts simply invalidate outstanding URLs (the UI requests a new one).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

PLAYBACK_TOKEN_TTL_S = 60
MAX_PLAYBACK_TOKENS = 4096


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class _Grant:
    job_id: str
    expires_at: datetime
    expires_monotonic: float


class PlaybackTokenStore:
    """Thread-safe in-memory store of hashed playback grants."""

    def __init__(
        self,
        ttl_s: float = PLAYBACK_TOKEN_TTL_S,
        max_entries: int = MAX_PLAYBACK_TOKENS,
    ) -> None:
        if ttl_s <= 0:
            raise ValueError("playback token TTL must be positive")
        self._ttl_s = ttl_s
        self._max_entries = max(1, max_entries)
        self._grants: dict[str, _Grant] = {}
        self._lock = threading.Lock()

    @property
    def ttl_s(self) -> float:
        return self._ttl_s

    def issue(self, job_id: str) -> tuple[str, datetime]:
        """Mint a token for ``job_id`` and return ``(token, expires_at)``."""
        token = secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=self._ttl_s)
        grant = _Grant(
            job_id=job_id,
            expires_at=expires_at,
            expires_monotonic=time.monotonic() + self._ttl_s,
        )
        with self._lock:
            self._purge_locked()
            while len(self._grants) >= self._max_entries:
                self._grants.pop(next(iter(self._grants)))
            self._grants[_digest(token)] = grant
        return token, expires_at

    def resolve(self, token: str, job_id: str) -> bool:
        """Return ``True`` only for an unexpired token issued for ``job_id``."""
        if not token or len(token) > 512:
            return False
        digest = _digest(token)
        with self._lock:
            self._purge_locked()
            grant = self._grants.get(digest)
            if grant is None:
                return False
            if not hmac.compare_digest(grant.job_id, job_id):
                return False
            return grant.expires_monotonic > time.monotonic()

    def revoke(self, token: str) -> None:
        with self._lock:
            self._grants.pop(_digest(token), None)

    def _purge_locked(self) -> None:
        now = time.monotonic()
        for key, grant in list(self._grants.items()):
            if grant.expires_monotonic <= now:
                self._grants.pop(key, None)

    def __len__(self) -> int:
        with self._lock:
            self._purge_locked()
            return len(self._grants)
