"""Single-use, short-lived WebSocket tickets.

The browser cannot send an Authorization header on a WebSocket. Instead of
putting a long-lived API key in the URL, the client authenticates over REST,
receives a random ticket and presents it in the first WebSocket message.

Both pending and recently consumed tickets are bounded. Pending tickets are
removed on consumption; a small, bounded store of consumed digests preserves
the specific ``ticket_used`` error without letting repeated issue/consume
cycles grow the store. Once a consumed digest is evicted, reuse is still
rejected, but as ``ticket_invalid``.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


class TicketError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class _Ticket:
    principal_id: str
    expires_monotonic: float
    expires_at: datetime


class LiveTicketStore:
    def __init__(
        self,
        ttl_s: float,
        *,
        max_pending: int = 128,
        max_per_principal: int = 8,
        max_consumed: int = 256,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_s <= 0:
            raise ValueError("ttl_s must be positive")
        if max_pending <= 0 or max_per_principal <= 0 or max_consumed <= 0:
            raise ValueError("ticket limits must be positive")
        self.ttl_s = ttl_s
        self.max_pending = max_pending
        self.max_per_principal = max_per_principal
        self.max_consumed = max_consumed
        self._clock = clock
        self._tickets: dict[str, _Ticket] = {}
        # Digests of recently consumed tickets, oldest first. Bounded so a
        # client cannot grow the store by issuing and consuming forever.
        self._used: OrderedDict[str, float] = OrderedDict()

    def __len__(self) -> int:
        """Total live entries (pending + recently consumed), always bounded."""
        return len(self._tickets) + len(self._used)

    @property
    def pending(self) -> int:
        return len(self._tickets)

    def pending_for(self, principal_id: str) -> int:
        return sum(1 for ticket in self._tickets.values() if ticket.principal_id == principal_id)

    def issue(self, principal_id: str, *, ttl_s: float | None = None) -> tuple[str, datetime]:
        self.prune()
        ttl = self.ttl_s if ttl_s is None else ttl_s
        if ttl <= 0:
            raise ValueError("ttl_s must be positive")
        if self.pending >= self.max_pending:
            raise TicketError("ticket_limit", "too many live tickets are pending")
        if self.pending_for(principal_id) >= self.max_per_principal:
            raise TicketError(
                "ticket_limit", "too many live tickets are pending for this principal"
            )
        token = secrets.token_urlsafe(32)
        now = self._clock()
        expires_at = datetime.now(UTC) + timedelta(seconds=ttl)
        self._tickets[_digest(token)] = _Ticket(
            principal_id=principal_id,
            expires_monotonic=now + ttl,
            expires_at=expires_at,
        )
        return token, expires_at

    def consume(self, token: str) -> str:
        key = _digest(token)
        if key in self._used:
            raise TicketError("ticket_used", "the live ticket has already been used")
        ticket = self._tickets.get(key)
        if ticket is None:
            raise TicketError("ticket_invalid", "the live ticket is invalid")
        if ticket.expires_monotonic <= self._clock():
            self._tickets.pop(key, None)
            raise TicketError("ticket_expired", "the live ticket has expired")
        self._tickets.pop(key, None)
        self._remember_used(key, ticket.expires_monotonic)
        return ticket.principal_id

    def invalidate(self, token: str) -> None:
        key = _digest(token)
        self._tickets.pop(key, None)
        self._used.pop(key, None)

    def clear(self) -> None:
        self._tickets.clear()
        self._used.clear()

    def prune(self) -> int:
        """Remove expired pending and consumed entries; return removed count."""
        now = self._clock()
        expired = [key for key, ticket in self._tickets.items() if ticket.expires_monotonic <= now]
        for key in expired:
            self._tickets.pop(key, None)
        expired_used = [key for key, expiry in self._used.items() if expiry <= now]
        for key in expired_used:
            self._used.pop(key, None)
        return len(expired) + len(expired_used)

    def _remember_used(self, key: str, expires_monotonic: float) -> None:
        self._used[key] = expires_monotonic
        self._used.move_to_end(key)
        while len(self._used) > self.max_consumed:
            self._used.popitem(last=False)

    def _prune(self) -> None:
        self.prune()


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


__all__ = ["LiveTicketStore", "TicketError"]
