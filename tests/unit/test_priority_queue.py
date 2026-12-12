from __future__ import annotations

import pytest

from voxmancer.jobs.priority_queue import AgingPriorityQueue, PriorityJobQueue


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
