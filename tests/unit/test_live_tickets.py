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


def test_pending_ticket_limits_are_global_and_per_principal() -> None:
    store = LiveTicketStore(ttl_s=30, max_pending=3, max_per_principal=2, clock=Clock())
    store.issue("a")
    store.issue("a")
    with pytest.raises(TicketError) as excinfo:
        store.issue("a")
    assert excinfo.value.code == "ticket_limit"
    store.issue("b")
    with pytest.raises(TicketError):
        store.issue("c")


def test_used_tickets_do_not_count_as_pending() -> None:
    store = LiveTicketStore(ttl_s=30, max_pending=1, max_per_principal=1, clock=Clock())
    token, _ = store.issue("p")
    assert store.pending == 1
    store.consume(token)
    assert store.pending == 0
    store.issue("p")


def test_prune_returns_the_number_removed() -> None:
    clock = Clock()
    store = LiveTicketStore(ttl_s=1, clock=clock)
    store.issue("p")
    clock.now += 2
    assert store.prune() == 1
    assert store.prune() == 0


def test_repeated_issue_and_consume_keeps_the_store_bounded() -> None:
    store = LiveTicketStore(
        ttl_s=30, max_pending=2, max_per_principal=2, max_consumed=8, clock=Clock()
    )
    tokens = []
    for _ in range(500):
        token, _ = store.issue("p")
        tokens.append(token)
        assert store.consume(token) == "p"
        assert len(store) <= 8
        assert store.pending == 0
    with pytest.raises(TicketError) as excinfo:
        store.consume(tokens[-1])
    assert excinfo.value.code == "ticket_used"
    # An old token was evicted from the bounded used store; reuse is still
    # rejected, now as invalid rather than used.
    with pytest.raises(TicketError) as excinfo:
        store.consume(tokens[0])
    assert excinfo.value.code == "ticket_invalid"


def test_used_entries_expire() -> None:
    clock = Clock()
    store = LiveTicketStore(ttl_s=5, max_consumed=8, clock=clock)
    token, _ = store.issue("p")
    store.consume(token)
    assert len(store) == 1
    clock.now += 6
    assert store.prune() == 1
    assert len(store) == 0
