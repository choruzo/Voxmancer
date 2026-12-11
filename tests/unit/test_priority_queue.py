from __future__ import annotations

import pytest

from voxmancer.jobs.priority_queue import PriorityJobQueue


@pytest.mark.asyncio
async def test_priority_then_fifo_order() -> None:
    queue = PriorityJobQueue()
    await queue.put("low", 0)
    await queue.put("urgent", 10)
    await queue.put("also-low", 0)
    assert await queue.get() == "urgent"
    assert await queue.get() == "low"
    assert await queue.get() == "also-low"


@pytest.mark.asyncio
async def test_sentinel_wakes_before_queued_jobs() -> None:
    queue = PriorityJobQueue()
    await queue.put("job", 5)
    queue.put_nowait(None)
    assert await queue.get() is None
    assert await queue.get() == "job"


@pytest.mark.asyncio
async def test_qsize_and_task_done() -> None:
    queue = PriorityJobQueue()
    await queue.put("a")
    assert queue.qsize() == 1
    assert await queue.get() == "a"
    queue.task_done()
    assert queue.qsize() == 0
