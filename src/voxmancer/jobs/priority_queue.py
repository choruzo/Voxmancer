"""Priority + FIFO queues used by the schedulers (ADR 0023, M6-R10/R19).

``PriorityJobQueue`` keeps a single entry per job id: re-enqueueing an existing
job updates its priority instead of creating a second entry that could be
dequeued twice. ``AgingPriorityQueue`` adds bounded aging so a low-priority
derived analysis cannot starve behind a stream of high-priority work.

Both queues expose the small part of the ``asyncio.Queue`` API the managers use
(``put``, ``put_nowait``, ``get``, ``task_done``, ``qsize``, ``empty``).
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
import time
from collections.abc import Callable

_SENTINEL_PRIORITY = 10**9

# Priority range accepted by the API and the schedulers. Aging must be able to
# move the lowest priority above the highest one, otherwise a continuous stream
# of high-priority work can starve it forever (M6-R24). One extra step beyond
# the full span also breaks ties strictly in favour of the older job.
PRIORITY_MIN = -10
PRIORITY_MAX = 10
MIN_AGING_BONUS = PRIORITY_MAX - PRIORITY_MIN + 1


class PriorityJobQueue:
    """Deduplicated priority heap; higher priority runs first, FIFO on ties."""

    def __init__(self) -> None:
        self._heap: list[tuple[int, int, str | None, int]] = []
        self._seq = itertools.count()
        self._entries: dict[str, tuple[int, int]] = {}
        self._sentinels = 0
        self._event = asyncio.Event()

    def _key(
        self, job_id: str | None, priority: int, version: int = 0
    ) -> tuple[int, int, str | None, int]:
        if job_id is None:
            return (-_SENTINEL_PRIORITY, next(self._seq), None, 0)
        return (-priority, next(self._seq), job_id, version)

    async def put(self, job_id: str | None, priority: int = 0) -> None:
        self.put_nowait(job_id, priority)

    def put_nowait(self, job_id: str | None, priority: int = 0) -> None:
        if job_id is None:
            self._sentinels += 1
            heapq.heappush(self._heap, self._key(None, 0))
            self._event.set()
            return
        current = self._entries.get(job_id)
        version = 0 if current is None else current[1] + 1
        self._entries[job_id] = (priority, version)
        heapq.heappush(self._heap, self._key(job_id, priority, version))
        self._event.set()

    def contains(self, job_id: str) -> bool:
        return job_id in self._entries

    def reprioritize(self, job_id: str, priority: int) -> bool:
        current = self._entries.get(job_id)
        if current is None:
            return False
        self.put_nowait(job_id, priority)
        return True

    def remove(self, job_id: str) -> bool:
        """Drop a queued entry; the stale heap record is skipped on ``get``."""
        return self._entries.pop(job_id, None) is not None

    async def get(self) -> str | None:
        # Heap mutations are synchronous, so two awaiting consumers cannot
        # interleave inside them.
        while True:
            if self._sentinels > 0:
                self._sentinels -= 1
                while self._heap:
                    _, _, job_id, _ = heapq.heappop(self._heap)
                    if job_id is None:
                        return None
                    self._reinsert_stale(job_id)
                return None
            while self._heap:
                _, _, job_id, version = heapq.heappop(self._heap)
                if job_id is None:
                    continue
                entry = self._entries.get(job_id)
                if entry is None or entry[1] != version:
                    continue
                del self._entries[job_id]
                return job_id
            self._event.clear()
            if self._entries or self._sentinels:
                continue
            await self._event.wait()

    def task_done(self) -> None:
        # ``join`` is not used by the scheduler; the counter is intentionally
        # not tracked, which keeps a deduplicated queue simple to reason about.
        return None

    def qsize(self) -> int:
        return len(self._entries) + self._sentinels

    def empty(self) -> bool:
        return not self._entries and self._sentinels == 0

    def _reinsert_stale(self, job_id: str) -> None:
        entry = self._entries.get(job_id)
        if entry is not None:
            priority, version = entry
            heapq.heappush(self._heap, self._key(job_id, priority, version))


class AgingPriorityQueue:
    """Priority queue with bounded aging and no duplicate entries.

    The effective priority is ``base_priority + bonus`` where ``bonus`` grows
    by one each ``aging_interval_s`` a job waits, capped at ``max_bonus``. The
    queue size is bounded by the admission control that feeds it.

    ``max_bonus`` must be at least :data:`MIN_AGING_BONUS` for the anti-
    starvation guarantee: with the accepted range ``-10..10`` a waiting job of
    priority ``-10`` only outranks a newly arrived priority ``10`` job after
    more than 20 steps. Application settings enforce that minimum; the
    constructor still accepts smaller values for isolated tests of the bound.
    """

    def __init__(
        self,
        *,
        aging_interval_s: float = 60.0,
        max_bonus: int = MIN_AGING_BONUS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._entries: dict[str, tuple[int, int, float]] = {}
        self._seq = itertools.count()
        self._sentinels = 0
        self._event = asyncio.Event()
        self._aging_interval_s = max(0.001, aging_interval_s)
        self._max_bonus = max(0, max_bonus)
        self._clock = clock

    def put_nowait(self, job_id: str | None, priority: int = 0) -> None:
        if job_id is None:
            self._sentinels += 1
        else:
            existing = self._entries.get(job_id)
            seq = existing[1] if existing is not None else next(self._seq)
            # A reprioritization keeps the original wait start so it cannot be
            # used to reset fairness; only the base priority changes.
            enqueued = existing[2] if existing is not None else self._clock()
            self._entries[job_id] = (priority, seq, enqueued)
        self._event.set()

    async def put(self, job_id: str | None, priority: int = 0) -> None:
        self.put_nowait(job_id, priority)

    def reprioritize(self, job_id: str, priority: int) -> bool:
        existing = self._entries.get(job_id)
        if existing is None:
            return False
        self._entries[job_id] = (priority, existing[1], existing[2])
        self._event.set()
        return True

    def remove(self, job_id: str) -> bool:
        return self._entries.pop(job_id, None) is not None

    def contains(self, job_id: str) -> bool:
        return job_id in self._entries

    def effective_priority(self, job_id: str) -> int | None:
        entry = self._entries.get(job_id)
        if entry is None:
            return None
        priority, _, enqueued = entry
        waited = max(0.0, self._clock() - enqueued)
        bonus = min(self._max_bonus, int(waited / self._aging_interval_s))
        return priority + bonus

    @property
    def max_bonus(self) -> int:
        return self._max_bonus

    async def get(self) -> str | None:
        while True:
            if self._sentinels > 0:
                self._sentinels -= 1
                return None
            if self._entries:
                now = self._clock()
                best_id: str | None = None
                best_key: tuple[int, int] | None = None
                for job_id, (priority, seq, enqueued) in self._entries.items():
                    waited = max(0.0, now - enqueued)
                    bonus = min(self._max_bonus, int(waited / self._aging_interval_s))
                    key = (priority + bonus, -seq)
                    if best_key is None or key > best_key:
                        best_key = key
                        best_id = job_id
                if best_id is not None:
                    del self._entries[best_id]
                    return best_id
            self._event.clear()
            if self._entries or self._sentinels:
                continue
            await self._event.wait()

    def task_done(self) -> None:
        return None

    def qsize(self) -> int:
        return len(self._entries) + self._sentinels

    def empty(self) -> bool:
        return not self._entries and self._sentinels == 0
