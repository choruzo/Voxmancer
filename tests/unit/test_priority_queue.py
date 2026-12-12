from __future__ import annotations

from typing import Any, cast

import pytest
from pydantic import ValidationError

from voxmancer.analysis.manager import AnalysisManager
from voxmancer.engines.registry import EngineRegistry
from voxmancer.jobs.manager import JobManager
from voxmancer.jobs.priority_queue import (
    MIN_AGING_BONUS,
    PRIORITY_MAX,
    PRIORITY_MIN,
    AgingPriorityQueue,
    PriorityJobQueue,
)
from voxmancer.models import Capabilities
from voxmancer.settings import Settings


@pytest.mark.asyncio
async def test_priority_queue_deduplicates_and_reprioritizes() -> None:
    queue = PriorityJobQueue()
    await queue.put("a", 0)
    await queue.put("b", 5)
    await queue.put("a", 10)
    assert queue.qsize() == 2
    assert await queue.get() == "a"
    assert await queue.get() == "b"
    assert queue.empty()


@pytest.mark.asyncio
async def test_priority_queue_keeps_fifo_within_priority() -> None:
    queue = PriorityJobQueue()
    for job in ("first", "second", "third"):
        await queue.put(job, 3)
    assert [await queue.get(), await queue.get(), await queue.get()] == [
        "first",
        "second",
        "third",
    ]


@pytest.mark.asyncio
async def test_aging_promotes_a_waiting_low_priority_job() -> None:
    now = {"value": 100.0}
    queue = AgingPriorityQueue(aging_interval_s=10.0, max_bonus=5, clock=lambda: now["value"])
    await queue.put("old-low", 0)
    now["value"] += 50.0  # 5 aging steps
    await queue.put("new-high", 5)
    # Effective priorities are both 5; FIFO wins for the older entry.
    assert await queue.get() == "old-low"


@pytest.mark.asyncio
async def test_aging_is_bounded_and_reprioritize_keeps_wait_start() -> None:
    now = {"value": 0.0}
    queue = AgingPriorityQueue(aging_interval_s=10.0, max_bonus=2, clock=lambda: now["value"])
    await queue.put("job", 0)
    now["value"] += 100.0
    assert queue.effective_priority("job") == 2
    assert queue.reprioritize("job", 4) is True
    assert queue.effective_priority("job") == 6


@pytest.mark.asyncio
async def test_min_priority_is_served_while_max_priority_keeps_arriving() -> None:
    now = {"value": 0.0}
    queue = AgingPriorityQueue(
        aging_interval_s=10.0,
        max_bonus=MIN_AGING_BONUS,
        clock=lambda: now["value"],
    )
    await queue.put("low", PRIORITY_MIN)
    served: list[str | None] = []
    for step in range(MIN_AGING_BONUS + 2):
        now["value"] += 10.0
        await queue.put(f"high-{step}", PRIORITY_MAX)
        served.append(await queue.get())
        if "low" in served:
            break
    assert "low" in served
    # The lowest priority waited the full span plus one step, not forever.
    assert len(served) <= MIN_AGING_BONUS + 1


@pytest.mark.parametrize("field", ["analysis_aging_max_bonus", "job_aging_max_bonus"])
def test_a_bonus_that_cannot_beat_the_priority_span_is_rejected(tmp_path, field) -> None:
    with pytest.raises(ValidationError):
        Settings(data_dir=tmp_path / "data", **{field: PRIORITY_MAX - PRIORITY_MIN})


def _fake_engine() -> object:
    class Engine:
        id = "fake"
        capabilities = Capabilities(
            id="fake",
            models=("m",),
            languages=("es",),
            transcript_modes=("verbatim",),
            segment_timestamps=True,
            word_timestamps=True,
            word_resolution_ms=10,
            native_streaming=False,
            max_concurrency=1,
            device="cpu",
        )

    return Engine()


def test_both_schedulers_use_the_aging_bonus_from_settings(tmp_path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    analysis = AnalysisManager(
        settings,
        cast(Any, None),
        blocking_runner=cast(Any, None),
    )
    assert analysis.queues["diarization"].max_bonus == settings.analysis_aging_max_bonus
    assert analysis.queues["llm"].max_bonus == settings.analysis_aging_max_bonus

    registry = EngineRegistry({"fake": cast(Any, _fake_engine())})
    jobs = JobManager(settings, cast(Any, None), registry)
    assert isinstance(jobs.queue, AgingPriorityQueue)
    assert jobs.queue.max_bonus == settings.job_aging_max_bonus
    assert settings.job_aging_max_bonus >= MIN_AGING_BONUS
