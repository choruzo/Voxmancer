from __future__ import annotations

import pytest

from voxmancer.live.tickets import LiveTicketStore, TicketError


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_ticket_is_single_use_and_bound_to_principal() -> None:
    store = LiveTicketStore(ttl_s=30, clock=Clock())
    token, expires = store.issue("principal-1")
    assert token
    assert expires.tzinfo is not None
    assert store.consume(token) == "principal-1"
    with pytest.raises(TicketError) as excinfo:
        store.consume(token)
    assert excinfo.value.code == "ticket_used"


def test_invalid_ticket() -> None:
    store = LiveTicketStore(ttl_s=30, clock=Clock())
    with pytest.raises(TicketError) as excinfo:
        store.consume("not-a-real-ticket")
    assert excinfo.value.code == "ticket_invalid"


def test_expired_ticket() -> None:
    clock = Clock()
    store = LiveTicketStore(ttl_s=5, clock=clock)
    token, _ = store.issue("p")
    clock.now += 6
    with pytest.raises(TicketError) as excinfo:
        store.consume(token)
    assert excinfo.value.code == "ticket_expired"


def test_prune_and_clear() -> None:
    clock = Clock()
    store = LiveTicketStore(ttl_s=1, clock=clock)
    token, _ = store.issue("p")
    assert len(store) == 1
    clock.now += 2
    store.issue("q")
    assert len(store) == 1
    store.clear()
    assert len(store) == 0
    with pytest.raises(TicketError):
        store.consume(token)


def test_invalidate() -> None:
    store = LiveTicketStore(ttl_s=30, clock=Clock())
    token, _ = store.issue("p")
    store.invalidate(token)
    with pytest.raises(TicketError):
        store.consume(token)
