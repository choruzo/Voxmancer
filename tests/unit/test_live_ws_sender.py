from __future__ import annotations

import asyncio
from typing import Any

import pytest

from voxmancer.api.live_ws import _sender
from voxmancer.settings import Settings


class SlowSocket:
    async def send_json(self, event: dict[str, Any]) -> None:
        await asyncio.sleep(10)


class FakeSession:
    def __init__(self) -> None:
        self.delivery_failed = False
        self.finished = False
        self.aborted = False
        self.state = type("State", (), {"value": "active"})()
        self._sent = False

    async def next_event(self, timeout_s: float) -> dict[str, Any] | None:
        await asyncio.sleep(0)
        if self._sent:
            return None
        self._sent = True
        return {"type": "final", "segment_id": 1, "text": "hola"}

    async def abort_delivery(self) -> None:
        self.aborted = True


@pytest.mark.asyncio
async def test_sender_aborts_when_a_send_times_out() -> None:
    settings = Settings(
        engine="fake",
        allow_fake_engine=True,
        live_send_timeout_s=0.01,
    )
    session = FakeSession()
    await _sender(SlowSocket(), session, settings)  # type: ignore[arg-type]
    assert session.aborted


@pytest.mark.asyncio
async def test_cancelled_websocket_reaps_both_io_tasks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-72: cancelling the endpoint must not leave the live connection busy."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from voxmancer.api import live_ws

    session = SimpleNamespace(session_id="test", ready_event=Mock(), disconnect=AsyncMock())
    manager = AsyncMock()
    manager.acquire_pending_connection.return_value = True
    manager.create_session.return_value = session
    socket = AsyncMock()
    socket.url = SimpleNamespace(scheme="ws")
    socket.client = None
    socket.headers = {}
    socket.app.state = SimpleNamespace(
        settings=Settings(), live_manager=manager, live_tickets=Mock()
    )
    hello = SimpleNamespace(ticket="test", config={}, reconnect=False)
    monkeypatch.setattr(live_ws, "_wait_for_hello", AsyncMock(return_value=hello))
    monkeypatch.setattr(live_ws, "validate_hello", lambda _: None)
    started = asyncio.Event()
    children: set[asyncio.Task[Any]] = set()

    async def blocked(*args: object) -> None:
        task = asyncio.current_task()
        assert task is not None
        children.add(task)
        if len(children) == 2:
            started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(live_ws, "_receiver", blocked)
    monkeypatch.setattr(live_ws, "_sender", blocked)
    endpoint = asyncio.create_task(live_ws.live_websocket(socket))
    await asyncio.wait_for(started.wait(), 2)
    endpoint.cancel()
    with pytest.raises(asyncio.CancelledError):
        await endpoint
    try:
        assert all(child.done() for child in children)
        session.disconnect.assert_awaited_once()
        manager.release_pending_connection.assert_awaited_once()
    finally:
        for child in children:
            child.cancel()
        await asyncio.gather(*children, return_exceptions=True)
