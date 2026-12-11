"""In-process audio access leases (M3-R03).

The retention sweeper must not unlink an audio file while a response is still
streaming it. Every served response acquires a lease keyed by the resolved file
path; the sweeper skips leased paths and recently accessed assets. A lease is a
refcount with a safety deadline, so a client that aborts without running the
background release still frees the file after ``AUDIO_LEASE_TTL_S``.

Only the API process reads and writes this registry; the scheduler lock
guarantees one instance per data directory, so a process-local registry is
enough and no database round-trip is needed on the hot streaming path.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import MutableMapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi.responses import FileResponse, JSONResponse
from starlette.types import Receive, Scope, Send

# Longer than the default max audio duration (4 h) so one playback never
# outlives its lease. A leaked lease delays deletion by at most this long.
AUDIO_LEASE_TTL_S = 6 * 3600.0
# The sweeper also skips recently accessed assets for this window, which covers
# a request that was just authorised but has not acquired its lease yet.
RECENT_ACCESS_GRACE_S = 600.0


def normalise(path: str | os.PathLike[str]) -> str:
    """Return a stable key for a path that may be relative or absolute."""
    candidate = Path(path)
    try:
        return str(candidate.resolve())
    except OSError:
        return str(candidate.absolute())


@dataclass
class _Lease:
    count: int
    expires_monotonic: float


class AudioLeaseRegistry:
    """Thread-safe refcount of audio paths currently being streamed."""

    def __init__(self, ttl_s: float = AUDIO_LEASE_TTL_S) -> None:
        self._ttl_s = ttl_s
        self._leases: dict[str, _Lease] = {}
        self._lock = threading.Lock()

    def acquire(self, path: str | os.PathLike[str]) -> str:
        key = normalise(path)
        deadline = time.monotonic() + self._ttl_s
        with self._lock:
            lease = self._leases.get(key)
            if lease is None or lease.expires_monotonic <= time.monotonic():
                self._leases[key] = _Lease(count=1, expires_monotonic=deadline)
            else:
                lease.count += 1
                lease.expires_monotonic = deadline
        return key

    def release(self, path: str | os.PathLike[str]) -> None:
        key = normalise(path)
        with self._lock:
            lease = self._leases.get(key)
            if lease is None:
                return
            lease.count -= 1
            if lease.count <= 0:
                self._leases.pop(key, None)

    def is_active(self, path: str | os.PathLike[str]) -> bool:
        key = normalise(path)
        now = time.monotonic()
        with self._lock:
            lease = self._leases.get(key)
            if lease is None:
                return False
            if lease.expires_monotonic <= now:
                self._leases.pop(key, None)
                return False
            return True

    def active_paths(self) -> set[str]:
        now = time.monotonic()
        with self._lock:
            for key, lease in list(self._leases.items()):
                if lease.expires_monotonic <= now:
                    self._leases.pop(key, None)
            return set(self._leases)

    def __len__(self) -> int:
        return len(self.active_paths())


class AudioFileResponse(FileResponse):
    """``FileResponse`` that answers ``410`` if the file vanished before sending.

    Starlette stats the file inside ``__call__``; a file removed between the
    route check and the send would otherwise raise and surface as ``500``. The
    lease held by the route makes this window almost unreachable, but an
    external deletion must still produce the documented ``410 audio_expired``.
    """

    def __init__(
        self,
        *args: Any,
        lease_registry: AudioLeaseRegistry | None = None,
        lease_key: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._lease_registry = lease_registry
        self._lease_key = lease_key

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            if not Path(self.path).is_file():
                response = JSONResponse(
                    status_code=410,
                    content={
                        "error": {
                            "code": "audio_expired",
                            "message": "the audio is no longer available",
                        }
                    },
                )
                await response(scope, receive, send)
                return
            await super().__call__(scope, receive, send)
        finally:
            # Starlette skips BackgroundTask when the client disconnects mid-send.
            # Release in ``finally`` so a dropped connection cannot pin a lease
            # (and therefore block DELETE) for the whole TTL.
            if self._lease_registry is not None and self._lease_key is not None:
                self._lease_registry.release(self._lease_key)


def redact_token_query(scope: MutableMapping[str, Any]) -> None:
    """Remove a playback token from the query string used by access logging.

    Uvicorn logs ``path + '?' + query_string`` after the response; rewriting the
    scope entry keeps the token out of the log while the route has already read
    it from ``request.query_params``.
    """
    query = scope.get("query_string", b"")
    if isinstance(query, bytes) and b"token=" in query:
        scope["query_string"] = b"token=<redacted>"
