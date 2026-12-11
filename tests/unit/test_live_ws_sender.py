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
