"""Priority + FIFO job queue used by the ASR scheduler (ADR 0023).

Higher priority runs first; within the same priority the insertion order is
preserved. It mirrors the small part of the ``asyncio.Queue`` API the manager
uses (``put``, ``put_nowait``, ``get``, ``task_done``, ``qsize``) so the
scheduler guarantees of M2 are unchanged.
"""

from __future__ import annotations

import asyncio
import itertools

_SENTINEL_PRIORITY = 10**9


class PriorityJobQueue:
    def __init__(self) -> None:
        self._queue: asyncio.PriorityQueue[tuple[int, int, str | None]] = asyncio.PriorityQueue()
        self._seq = itertools.count()

    def _key(self, job_id: str | None, priority: int) -> tuple[int, int, str | None]:
        if job_id is None:
            return (-_SENTINEL_PRIORITY, next(self._seq), None)
        return (-priority, next(self._seq), job_id)

    async def put(self, job_id: str | None, priority: int = 0) -> None:
        await self._queue.put(self._key(job_id, priority))

    def put_nowait(self, job_id: str | None, priority: int = 0) -> None:
        self._queue.put_nowait(self._key(job_id, priority))

    async def get(self) -> str | None:
        _, _, job_id = await self._queue.get()
        return job_id

    def task_done(self) -> None:
        self._queue.task_done()

    def qsize(self) -> int:
        return self._queue.qsize()

    def empty(self) -> bool:
        return self._queue.empty()
