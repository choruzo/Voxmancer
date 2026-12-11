#!/usr/bin/env python3
"""Per-run process-tree sampling for M4 benchmarks (methodology finding M4-R02).

Why this exists
---------------
``resource.getrusage(RUSAGE_CHILDREN).ru_maxrss`` is a *high-water mark across
every child ever reaped by the process*. In a multi-rep benchmark it therefore
reports the largest child of the whole run, not the peak of the run being
measured, and it cannot say which process produced it. M4-R02 requires a
per-run measurement instead.

This module samples the live process tree (the engine child and, for in-process
engines, the benchmark process itself) and records:

- ``VmHWM`` of the root process: kernel-maintained peak RSS for that process.
- Aggregate RSS of the whole tree, sampled at a fixed interval.
- Aggregate PSS when ``/proc/<pid>/smaps_rollup`` is readable (better than RSS
  for shared pages; not always available).
- ``MemAvailable`` from ``/proc/meminfo`` so a run can prove it stayed above
  the safety floor.

Every value is measured; nothing is estimated. If a source is unavailable the
field is ``None`` with a documented reason, never ``0``.

Limitations (recorded in the result payload, not hidden):

- Sampling is discrete: a short spike between two samples can be missed. The
  interval is recorded and kept small (default 50 ms).
- ``VmHWM`` is per process; aggregate tree peak is a sampled maximum, not a
  kernel high-water mark.
- PSS requires permission to read ``smaps_rollup`` (normally true for own
  children) and is unavailable on some kernels.
- The sampler itself runs in the parent process and is not counted against the
  engine; its own CPU cost is reported as ``sampler_cpu_s``.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any

PROC = Path("/proc")
DEFAULT_INTERVAL_S = 0.05
MEMORY_FLOOR_MIB = 1024.0


def read_meminfo() -> dict[str, int]:
    """Parse /proc/meminfo into a {key: bytes} map (Linux reports KiB)."""
    values: dict[str, int] = {}
    try:
        text = (PROC / "meminfo").read_text(encoding="utf-8")
    except OSError:
        return values
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if not parts:
            continue
        try:
            value = int(parts[0])
        except ValueError:
            continue
        values[name.strip()] = value * 1024
    return values


def mem_available_bytes() -> int | None:
    return read_meminfo().get("MemAvailable")


def _read_status(pid: int) -> dict[str, int]:
    """Return VmRSS/VmHWM (bytes) for one pid; empty when it disappears."""
    try:
        text = (PROC / str(pid) / "status").read_text(encoding="utf-8")
    except OSError:
        return {}
    values: dict[str, int] = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if not parts:
            continue
        try:
            value = int(parts[0])
        except ValueError:
            continue
        values[name.strip()] = value * 1024
    return values


def read_rss_bytes(pid: int) -> int | None:
    return _read_status(pid).get("VmRSS")


def read_hwm_bytes(pid: int) -> int | None:
    return _read_status(pid).get("VmHWM")


def read_pss_bytes(pid: int) -> int | None:
    """PSS from smaps_rollup; None when the kernel or permissions deny it."""
    try:
        text = (PROC / str(pid) / "smaps_rollup").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("Pss:"):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    return int(parts[1]) * 1024
                except ValueError:
                    return None
    return None


def read_cpu_jiffies(pid: int) -> tuple[int, int] | None:
    """Return (utime, stime) in clock ticks for one pid."""
    try:
        text = (PROC / str(pid) / "stat").read_text(encoding="utf-8")
    except OSError:
        return None
    # The comm field can contain spaces in parentheses; split after the last ')'.
    close = text.rfind(")")
    if close < 0:
        return None
    fields = text[close + 2 :].split()
    if len(fields) < 13:
        return None
    try:
        return int(fields[11]), int(fields[12])
    except (IndexError, ValueError):
        return None


def _children_of(pid: int) -> list[int]:
    """Direct children via /proc/<pid>/task/*/children, falling back to /proc scan."""
    children: set[int] = set()
    found_any = False
    task_dir = PROC / str(pid) / "task"
    try:
        tids = [entry.name for entry in task_dir.iterdir() if entry.name.isdigit()]
    except OSError:
        tids = []
    for tid in tids:
        try:
            raw = (task_dir / tid / "children").read_text(encoding="utf-8").split()
        except OSError:
            continue
        found_any = True
        for item in raw:
            if item.isdigit():
                children.add(int(item))
    if found_any or tids:
        return sorted(children)
    # Fallback for old kernels without task/*/children.
    try:
        entries = list(PROC.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8")
        except OSError:
            continue
        close = stat.rfind(")")
        if close < 0:
            continue
        fields = stat[close + 2 :].split()
        if len(fields) >= 2 and fields[1] == str(pid):
            children.add(int(entry.name))
    return sorted(children)


def process_tree(root_pid: int) -> list[int]:
    """Return the root pid plus every live descendant, breadth-first."""
    seen: set[int] = set()
    queue = [root_pid]
    while queue:
        pid = queue.pop(0)
        if pid in seen:
            continue
        seen.add(pid)
        queue.extend(child for child in _children_of(pid) if child not in seen)
    return sorted(seen)


@dataclass
class TreeSample:
    t: float
    root_pid: int
    processes: int
    rss_bytes: int
    pss_bytes: int | None
    root_hwm_bytes: int | None
    mem_available_bytes: int | None


@dataclass
class SamplingResult:
    method: str
    root_pid: int
    interval_s: float
    pss_interval_s: float
    samples: int
    duration_s: float
    peak_rss_bytes: int | None
    peak_pss_bytes: int | None
    root_peak_hwm_bytes: int | None
    baseline_rss_bytes: int | None
    peak_inference_rss_bytes: int | None
    min_mem_available_bytes: int | None
    sampler_cpu_s: float
    pss_available: bool
    peak_processes: int
    limitations: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "root_pid": self.root_pid,
            "interval_s": self.interval_s,
            "pss_interval_s": self.pss_interval_s,
            "samples": self.samples,
            "duration_s": round(self.duration_s, 4),
            "peak_rss_bytes": self.peak_rss_bytes,
            "peak_pss_bytes": self.peak_pss_bytes,
            "root_peak_hwm_bytes": self.root_peak_hwm_bytes,
            "baseline_rss_bytes": self.baseline_rss_bytes,
            "peak_inference_rss_bytes": self.peak_inference_rss_bytes,
            "min_mem_available_bytes": self.min_mem_available_bytes,
            "sampler_cpu_s": round(self.sampler_cpu_s, 6),
            "pss_available": self.pss_available,
            "peak_processes": self.peak_processes,
            "limitations": list(self.limitations),
        }


class ProcessTreeSampler:
    """Sample one process tree for the duration of one measured run.

    ``start_for_pid`` is used by subprocess adapters: the engine calls it as
    soon as the child exists. ``start`` with no pid samples the current process
    tree (in-process engines).
    """

    def __init__(
        self, *, interval_s: float = DEFAULT_INTERVAL_S, pss_interval_s: float = 0.5
    ) -> None:
        if interval_s <= 0:
            raise ValueError("interval_s must be > 0")
        if pss_interval_s <= 0:
            raise ValueError("pss_interval_s must be > 0")
        self.interval_s = interval_s
        self.pss_interval_s = pss_interval_s
        self._thread: Thread | None = None
        self._stop = Event()
        self._lock = Lock()
        self._root_pid: int | None = None
        self._samples: list[TreeSample] = []
        self._started_at = 0.0
        self._baseline: int | None = None
        self._pss_available = False
        self._sampler_cpu = 0.0
        self._last_pss_at = 0.0

    @property
    def root_pid(self) -> int | None:
        return self._root_pid

    def start_for_pid(self, pid: int) -> None:
        if self._thread is not None:
            return
        self._root_pid = int(pid)
        self._start()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._root_pid = os.getpid()
        self._start()

    def _start(self) -> None:
        self._started_at = time.perf_counter()
        self._stop.clear()
        self._thread = Thread(target=self._sample_loop, name="procmon-sampler", daemon=True)
        self._thread.start()

    def _sample_loop(self) -> None:
        while not self._stop.is_set():
            cpu_started = time.perf_counter()
            self._sample_once()
            self._sampler_cpu += time.perf_counter() - cpu_started
            self._stop.wait(self.interval_s)

    def _sample_once(self) -> None:
        root = self._root_pid
        if root is None:
            return
        pids = process_tree(root)
        rss = 0
        for pid in pids:
            value = read_rss_bytes(pid)
            if value is not None:
                rss += value
        now = time.perf_counter()
        pss: int | None = None
        if now - self._last_pss_at >= self.pss_interval_s:
            pss_total = 0
            pss_ok = False
            for pid in pids:
                pss_value = read_pss_bytes(pid)
                if pss_value is not None:
                    pss_total += pss_value
                    pss_ok = True
            if pss_ok:
                pss = pss_total
                self._pss_available = True
            self._last_pss_at = now
        hwm = read_hwm_bytes(root)
        with self._lock:
            if self._baseline is None and rss:
                self._baseline = rss
            self._samples.append(
                TreeSample(
                    t=now,
                    root_pid=root,
                    processes=len(pids),
                    rss_bytes=rss,
                    pss_bytes=pss,
                    root_hwm_bytes=hwm,
                    mem_available_bytes=mem_available_bytes(),
                )
            )

    def stop(self) -> SamplingResult:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=5.0)
        duration = time.perf_counter() - self._started_at if self._started_at else 0.0
        with self._lock:
            samples = list(self._samples)
        peak_rss = max((s.rss_bytes for s in samples), default=None)
        peak_pss = max((s.pss_bytes for s in samples if s.pss_bytes is not None), default=None)
        root_hwm = max(
            (s.root_hwm_bytes for s in samples if s.root_hwm_bytes is not None), default=None
        )
        min_free = min(
            (s.mem_available_bytes for s in samples if s.mem_available_bytes is not None),
            default=None,
        )
        baseline = self._baseline
        inference = None
        if peak_rss is not None and baseline is not None:
            inference = max(0, peak_rss - baseline)
        limitations = [
            "discrete sampling can miss spikes between samples",
            f"PSS is sampled every {self.pss_interval_s:g} s, RSS every {self.interval_s:g} s",
            "aggregate peak is a sampled maximum, not a kernel high-water mark",
            "VmHWM covers the root process only",
        ]
        if not self._pss_available:
            limitations.append("PSS unavailable (smaps_rollup not readable)")
        return SamplingResult(
            method="proc-tree-sampler",
            root_pid=self._root_pid or 0,
            interval_s=self.interval_s,
            pss_interval_s=self.pss_interval_s,
            samples=len(samples),
            duration_s=duration,
            peak_rss_bytes=peak_rss,
            peak_pss_bytes=peak_pss,
            root_peak_hwm_bytes=root_hwm,
            baseline_rss_bytes=baseline,
            peak_inference_rss_bytes=inference,
            min_mem_available_bytes=min_free,
            sampler_cpu_s=self._sampler_cpu,
            pss_available=self._pss_available,
            peak_processes=max((s.processes for s in samples), default=0),
            limitations=limitations,
        )


class MemoryGuard:
    """Watch MemAvailable and trip a cancel Event below a safety floor.

    The floor is deliberately generous (default 1 GiB) because a 512 MiB floor
    on an 11 GiB host leaves no room for the kernel, the page cache and the
    next model shard; M4-R02 and the review both flagged 512 MiB as too tight.
    """

    def __init__(
        self,
        *,
        floor_mib: float = MEMORY_FLOOR_MIB,
        interval_s: float = 0.2,
        cancel_event: Event,
    ) -> None:
        if floor_mib <= 0:
            raise ValueError("floor_mib must be > 0")
        self.floor_bytes = int(floor_mib * 1024 * 1024)
        self.floor_mib = floor_mib
        self.interval_s = interval_s
        self.cancel_event = cancel_event
        self.tripped = False
        self.min_available_bytes: int | None = None
        self._stop = Event()
        self._thread: Thread | None = None
        self._samples: list[tuple[float, int]] = []

    def start(self) -> None:
        self._thread = Thread(target=self._loop, name="memory-guard", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            available = mem_available_bytes()
            if available is not None:
                self._samples.append((time.perf_counter(), available))
                if self.min_available_bytes is None or available < self.min_available_bytes:
                    self.min_available_bytes = available
                if available < self.floor_bytes and not self.tripped:
                    self.tripped = True
                    self.cancel_event.set()
            self._stop.wait(self.interval_s)

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        durations = [t for t, _ in self._samples]
        return {
            "method": "memavailable-watchdog",
            "floor_mib": self.floor_mib,
            "interval_s": self.interval_s,
            "tripped": self.tripped,
            "min_available_bytes": self.min_available_bytes,
            "samples": len(self._samples),
            "window_s": round(durations[-1] - durations[0], 3) if len(durations) > 1 else 0.0,
        }


def snapshot(root_pid: int | None = None) -> dict[str, Any]:
    """One-shot tree snapshot; used by the CLI and the independent observer."""
    pid = root_pid or os.getpid()
    pids = process_tree(pid)
    rss = 0
    pss = 0
    pss_ok = False
    for item in pids:
        value = read_rss_bytes(item)
        if value is not None:
            rss += value
        pss_value = read_pss_bytes(item)
        if pss_value is not None:
            pss += pss_value
            pss_ok = True
    return {
        "root_pid": pid,
        "processes": len(pids),
        "pids": pids,
        "rss_bytes": rss,
        "pss_bytes": pss if pss_ok else None,
        "root_hwm_bytes": read_hwm_bytes(pid),
        "mem_available_bytes": mem_available_bytes(),
        "pss_available": pss_ok,
    }


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Per-run process tree sampler (M4-R02)")
    parser.add_argument("--pid", type=int, default=None)
    parser.add_argument("--seconds", type=float, default=0.0)
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_S)
    args = parser.parse_args(argv)
    if args.seconds <= 0:
        print(json.dumps(snapshot(args.pid), indent=2))
        return 0
    sampler = ProcessTreeSampler(interval_s=args.interval)
    if args.pid is None:
        sampler.start()
    else:
        sampler.start_for_pid(args.pid)
    time.sleep(args.seconds)
    print(json.dumps(sampler.stop().as_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
