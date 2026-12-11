"""Opt-in in-process memory diagnostics for M4-R11.

The two-hour soak left one open question: the API process RSS grew from 94.37
to 119.18 MiB even though every other resource stayed bounded. This module is
the instrument used to answer *what* grew, without changing production
behaviour:

- it is disabled unless ``VOXMANCER_MEMORY_PROBE_PATH`` is set;
- it samples from a task on the running event loop (so ``asyncio.all_tasks`` is
  safe) and writes one JSON object per line to that path;
- it reports RSS/PSS/Private_Dirty, thread and file-descriptor counts, retained
  Python allocations from ``tracemalloc``, garbage-collector counts and the size
  of the long-lived structures that could plausibly leak (job manager maps,
  playback grants, audio leases).

It never sends data over the network and never writes to the data directory.
Values that cannot be read are ``None`` with a reason, never ``0``.

Why not call ``gc.collect()`` periodically? That would mask a leak instead of
finding it. The probe only observes; the soak and benchmark harnesses decide.
"""

from __future__ import annotations

import asyncio
import gc
import json
import os
import threading
import time
import tracemalloc
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROC = Path("/proc")
DEFAULT_INTERVAL_S = 30.0
_TOP_ALLOCATIONS = 25
_TOP_GC_TYPES = 25
_MAX_TRACEBACK_FRAMES = 4


@dataclass(frozen=True, slots=True)
class MemorySample:
    """One observation; every nullable field is nullable for a documented reason."""

    t_monotonic: float
    wall_utc: str
    rss_bytes: int | None
    pss_bytes: int | None
    private_dirty_bytes: int | None
    anonymous_bytes: int | None
    vm_data_bytes: int | None
    threads: int | None
    fds: int | None
    sqlite_fds: int | None
    fd_names: list[str]
    aiosqlite_threads: int | None
    thread_comms: dict[str, int]
    asyncio_tasks: int | None
    asyncio_task_names: list[str] = field(default_factory=list)
    tracemalloc_current_bytes: int | None = None
    tracemalloc_peak_bytes: int | None = None
    tracemalloc_top: list[dict[str, Any]] = field(default_factory=list)
    gc_tracked_objects: int | None = None
    gc_collections: dict[str, int] | None = None
    gc_top_types: list[dict[str, Any]] = field(default_factory=list)
    long_lived: dict[str, int] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "t_monotonic": round(self.t_monotonic, 3),
            "wall_utc": self.wall_utc,
            "rss_bytes": self.rss_bytes,
            "pss_bytes": self.pss_bytes,
            "private_dirty_bytes": self.private_dirty_bytes,
            "anonymous_bytes": self.anonymous_bytes,
            "vm_data_bytes": self.vm_data_bytes,
            "threads": self.threads,
            "fds": self.fds,
            "sqlite_fds": self.sqlite_fds,
            "fd_names": self.fd_names,
            "aiosqlite_threads": self.aiosqlite_threads,
            "thread_comms": self.thread_comms,
            "asyncio_tasks": self.asyncio_tasks,
            "asyncio_task_names": self.asyncio_task_names,
            "tracemalloc_current_bytes": self.tracemalloc_current_bytes,
            "tracemalloc_peak_bytes": self.tracemalloc_peak_bytes,
            "tracemalloc_top": self.tracemalloc_top,
            "gc_tracked_objects": self.gc_tracked_objects,
            "gc_collections": self.gc_collections,
            "gc_top_types": self.gc_top_types,
            "long_lived": self.long_lived,
        }


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _status_values(proc_root: Path) -> dict[str, int]:
    text = _read_text(proc_root / "self" / "status")
    if text is None:
        return {}
    values: dict[str, int] = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if not parts:
            continue
        try:
            raw = int(parts[0])
        except ValueError:
            continue
        values[name.strip()] = raw if name.strip() == "Threads" else raw * 1024
    return values


def _smaps_rollup(proc_root: Path) -> dict[str, int]:
    text = _read_text(proc_root / "self" / "smaps_rollup")
    if text is None:
        return {}
    values: dict[str, int] = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if not parts:
            continue
        try:
            values[name.strip()] = int(parts[0]) * 1024
        except ValueError:
            continue
    return values


def _fd_targets(proc_root: Path) -> list[str]:
    directory = proc_root / "self" / "fd"
    try:
        entries = list(directory.iterdir())
    except OSError:
        return []
    targets: list[str] = []
    for entry in entries:
        try:
            targets.append(os.readlink(entry))
        except OSError:
            continue
    return targets


def _thread_names(proc_root: Path) -> list[str]:
    directory = proc_root / "self" / "task"
    try:
        entries = [entry for entry in directory.iterdir() if entry.name.isdigit()]
    except OSError:
        return []
    names: list[str] = []
    for entry in entries:
        text = _read_text(entry / "comm")
        if text is not None:
            names.append(text.strip())
    return names


def _short_frame(frame: tracemalloc.Frame | None) -> dict[str, Any] | None:
    """A traceback frame with no absolute host path."""
    if frame is None:
        return None
    filename = os.path.basename(frame.filename)
    return {
        "file": filename,
        "line": frame.lineno,
    }


def _top_allocations(limit: int = _TOP_ALLOCATIONS) -> list[dict[str, Any]]:
    snapshot = tracemalloc.take_snapshot()
    stats = snapshot.statistics("lineno")
    output: list[dict[str, Any]] = []
    for stat in stats[:limit]:
        trace = stat.traceback
        frames: list[dict[str, Any]] = []
        for frame in trace[:_MAX_TRACEBACK_FRAMES]:
            entry = _short_frame(frame)
            if entry is not None:
                frames.append(entry)
        output.append(
            {
                "size_bytes": int(stat.size),
                "count": int(stat.count),
                "frames": frames,
            }
        )
    return output


def _gc_top_types(limit: int = _TOP_GC_TYPES) -> tuple[int, list[dict[str, Any]]]:
    objects = gc.get_objects()
    counts: dict[str, int] = {}
    for item in objects:
        name = type(item).__qualname__
        counts[name] = counts.get(name, 0) + 1
    ranked = sorted(counts.items(), key=lambda pair: pair[1], reverse=True)[:limit]
    return len(objects), [{"type": name, "count": count} for name, count in ranked]


def capture(
    *,
    proc_root: Path = PROC,
    data_dir: Path | None = None,
    long_lived: Callable[[], dict[str, int]] | None = None,
    include_tracemalloc: bool = True,
    include_gc: bool = True,
) -> MemorySample:
    """Take one sample without mutating the process (no ``gc.collect``)."""
    status = _status_values(proc_root)
    rollup = _smaps_rollup(proc_root)
    targets = _fd_targets(proc_root)
    thread_names = _thread_names(proc_root)

    sqlite_fds = 0
    if data_dir is not None:
        # Match by basename, not by the absolute prefix: an open fd may report a
        # relative path or a " (deleted)" suffix, and both would hide a real
        # connection from the counter.
        database_names = {"voxmancer.db", "voxmancer.db-wal", "voxmancer.db-shm"}
        sqlite_fds = sum(1 for target in targets if Path(target).name in database_names)

    loop = asyncio.get_running_loop()
    tasks = asyncio.all_tasks(loop)
    task_names = sorted({task.get_name() for task in tasks})

    traced_current = traced_peak = None
    top: list[dict[str, Any]] = []
    if include_tracemalloc and tracemalloc.is_tracing():
        traced_current, traced_peak = tracemalloc.get_traced_memory()
        top = _top_allocations()

    tracked = None
    gc_stats: dict[str, int] | None = None
    top_types: list[dict[str, Any]] = []
    if include_gc:
        tracked, top_types = _gc_top_types()
        gc_stats = {
            f"gen{index}_collections": int(stats["collections"])
            for index, stats in enumerate(gc.get_stats())
        }

    return MemorySample(
        t_monotonic=time.monotonic(),
        wall_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        rss_bytes=status.get("VmRSS"),
        pss_bytes=rollup.get("Pss"),
        private_dirty_bytes=rollup.get("Private_Dirty"),
        anonymous_bytes=rollup.get("Anonymous"),
        vm_data_bytes=status.get("VmData"),
        threads=status.get("Threads") or len(thread_names) or None,
        fds=len(targets) if targets else None,
        sqlite_fds=sqlite_fds if data_dir is not None else None,
        fd_names=sorted({Path(target).name for target in targets})[:40],
        aiosqlite_threads=sum(1 for name in thread_names if name.startswith("aiosqlite")),
        thread_comms={name: thread_names.count(name) for name in sorted(set(thread_names))},
        asyncio_tasks=len(tasks),
        asyncio_task_names=task_names,
        tracemalloc_current_bytes=traced_current,
        tracemalloc_peak_bytes=traced_peak,
        tracemalloc_top=top,
        gc_tracked_objects=tracked,
        gc_collections=gc_stats,
        gc_top_types=top_types,
        long_lived=long_lived() if long_lived is not None else None,
    )


class MemoryProbe:
    """Opt-in background sampler that writes JSONL to ``path``."""

    def __init__(
        self,
        path: Path,
        *,
        interval_s: float = DEFAULT_INTERVAL_S,
        data_dir: Path | None = None,
        long_lived: Callable[[], dict[str, int]] | None = None,
    ) -> None:
        if interval_s <= 0:
            raise ValueError("interval_s must be positive")
        self.path = Path(path)
        self.interval_s = interval_s
        self.data_dir = data_dir
        self.long_lived = long_lived
        self._task: asyncio.Task[None] | None = None
        self._sink: Any = None
        self.samples = 0

    def start(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._sink = self.path.open("a", encoding="utf-8")
        self._task = (loop or asyncio.get_running_loop()).create_task(
            self._run(), name="memory-probe"
        )

    async def _run(self) -> None:
        while True:
            try:
                sample = capture(
                    data_dir=self.data_dir,
                    long_lived=self.long_lived,
                )
                self._sink.write(json.dumps(sample.as_dict(), ensure_ascii=False) + "\n")
                self._sink.flush()
                self.samples += 1
            except Exception as exc:  # noqa: BLE001 - diagnostics must not kill the app
                self._sink.write(
                    json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False) + "\n"
                )
                self._sink.flush()
            await asyncio.sleep(self.interval_s)

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self._sink is not None:
            self._sink.close()
            self._sink = None


def start_tracemalloc_if_requested(path: Path | None) -> bool:
    """Start tracemalloc before the app allocates, when the probe is enabled."""
    if path is None:
        return False
    if not tracemalloc.is_tracing():
        tracemalloc.start(25)
    return True


def thread_summary() -> dict[str, Any]:
    """Process-wide thread inventory, useful when RSS grows without Python objects."""
    return {
        "threads": [
            {"name": thread.name, "daemon": thread.daemon, "alive": thread.is_alive()}
            for thread in threading.enumerate()
        ]
    }
