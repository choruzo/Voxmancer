from __future__ import annotations

import asyncio
from typing import Any, cast

import pytest

from voxmancer.engines.registry import build_registry
from voxmancer.jobs.manager import JobManager
from voxmancer.settings import Settings


@pytest.mark.asyncio
async def test_engine_slot_is_shared_and_serialized() -> None:
    settings = Settings(engine="fake", allow_fake_engine=True)
    registry = build_registry(settings)
    manager = JobManager(settings, cast(Any, None), registry)
    active = 0
    max_active = 0

    async def worker(name: str) -> None:
        nonlocal active, max_active
        async with manager.engine_slot("fake"):
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.02)
            active -= 1
        assert name

    await asyncio.gather(worker("a"), worker("b"))
    assert max_active == 1


def test_unknown_engine_slot() -> None:
    settings = Settings(engine="fake", allow_fake_engine=True)
    registry = build_registry(settings)
    manager = JobManager(settings, cast(Any, None), registry)
    with pytest.raises(LookupError):
        manager.engine_slot("missing")
