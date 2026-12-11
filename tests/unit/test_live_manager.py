from __future__ import annotations

import asyncio
import threading
import time
from contextlib import suppress
from typing import Any, cast

import pytest

from voxmancer.engines.registry import EngineRegistry, build_registry
from voxmancer.jobs.manager import JobManager
from voxmancer.models import Capabilities, TranscriptionRequest, TranscriptionResult
from voxmancer.settings import Settings


class DummyEngine:
    supports_cancellation = True

    def __init__(self, engine_id: str, max_concurrency: int) -> None:
        self.id = engine_id
        self.capabilities = Capabilities(
            id=engine_id,
            models=("m",),
            languages=("es",),
            transcript_modes=("verbatim",),
            segment_timestamps=True,
            word_timestamps=True,
            word_resolution_ms=10,
            native_streaming=False,
            max_concurrency=max_concurrency,
            device="cpu",
        )

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        raise NotImplementedError

    def transcribe_controlled(
        self, request: TranscriptionRequest, *, cancel_event: Any, timeout_s: Any
    ) -> TranscriptionResult:
        raise NotImplementedError


def manager_for(settings: Settings, engines: list[DummyEngine]) -> JobManager:
    registry = EngineRegistry({engine.id: cast(Any, engine) for engine in engines})
    return JobManager(settings, cast(Any, None), registry)


@pytest.mark.asyncio
async def test_global_budget_is_shared_across_engines() -> None:
    settings = Settings(
        max_concurrent_jobs=2, max_concurrent_inference=1, engine="fake", allow_fake_engine=True
    )
    manager = manager_for(settings, [DummyEngine("a", 2), DummyEngine("b", 2)])
    active = 0
    maximum = 0
    lock = threading.Lock()

    async def worker(engine_id: str) -> None:
        nonlocal active, maximum
        async with manager.inference_slot(engine_id):
            with lock:
                active += 1
                maximum = max(maximum, active)
            await asyncio.sleep(0.03)
            with lock:
                active -= 1

    await asyncio.gather(worker("a"), worker("b"), worker("a"), worker("b"))
    assert maximum == 1


@pytest.mark.asyncio
async def test_per_engine_limit_survives_a_larger_global_budget() -> None:
    settings = Settings(
        max_concurrent_jobs=4, max_concurrent_inference=4, engine="fake", allow_fake_engine=True
    )
    manager = manager_for(settings, [DummyEngine("a", 1), DummyEngine("b", 1)])
    active: dict[str, int] = {"a": 0, "b": 0}
    maximum: dict[str, int] = {"a": 0, "b": 0}
    total = 0
    total_max = 0
    lock = threading.Lock()

    async def worker(engine_id: str) -> None:
        nonlocal total, total_max
        async with manager.inference_slot(engine_id):
            with lock:
                active[engine_id] += 1
                total += 1
                maximum[engine_id] = max(maximum[engine_id], active[engine_id])
                total_max = max(total_max, total)
            await asyncio.sleep(0.03)
            with lock:
                active[engine_id] -= 1
                total -= 1

    await asyncio.gather(*(worker(engine_id) for engine_id in ("a", "b") for _ in range(3)))
    assert maximum == {"a": 1, "b": 1}
    assert total_max == 2


@pytest.mark.asyncio
async def test_cancelled_slot_waiter_releases_nothing_it_did_not_hold() -> None:
    settings = Settings(engine="fake", allow_fake_engine=True)
    manager = manager_for(settings, [DummyEngine("a", 1)])
    held = asyncio.Event()
    release = asyncio.Event()

    async def holder() -> None:
        async with manager.inference_slot("a"):
            held.set()
            await release.wait()

    holder_task = asyncio.create_task(holder())
    await held.wait()
    waiter = asyncio.create_task(_enter(manager, "a"))
    await asyncio.sleep(0.02)
    waiter.cancel()
    with suppress(asyncio.CancelledError):
        await waiter
    assert waiter.cancelled()
    release.set()
    await holder_task
    async with asyncio.timeout(0.5):
        async with manager.inference_slot("a"):
            pass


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


@pytest.mark.asyncio
async def test_blocking_cancellation_waits_for_the_thread() -> None:
    settings = Settings(engine="fake", allow_fake_engine=True)
    manager = manager_for(settings, [DummyEngine("a", 1)])
    started = threading.Event()
    finished = threading.Event()

    def blocking() -> None:
        started.set()
        time.sleep(0.2)
        finished.set()

    task = asyncio.create_task(manager.run_blocking(blocking))
    await asyncio.to_thread(started.wait, 1.0)
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    assert finished.is_set()
    assert manager.active_processes == 0


async def _enter(manager: JobManager, engine_id: str) -> None:
    async with manager.inference_slot(engine_id):
        pass
