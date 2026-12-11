#!/usr/bin/env python3
"""Independent observability contrast for M4.1 (protocol v0.2, experiment M4-E01).

Voxmancer reports its own CPU, RSS, memory and disk numbers. This harness asks a
simple question: **do those numbers agree with an external sampler that reads
``/proc`` directly?** It samples two independent sources at the same cadence and
compares them pairwise.

Voxmancer side (the claim):

- ``GET /api/v1/system`` -> ``resources`` (CPU, process/inference RSS, memory,
  disk) and ``metrics.availability``.
- ``GET /metrics`` -> the same values as Prometheus gauges, plus
  ``voxmancer_metric_available``.
- ``GET /api/v1/stats`` -> accumulated audio seconds (used for the duration
  check).

Independent side (the reference), read straight from ``/proc``:

- API pid ``VmRSS``/``VmHWM`` from ``/proc/<pid>/status``.
- API pid CPU jiffies delta from ``/proc/<pid>/stat`` (``utime + stime``) over
  wall time (diagnostic: Voxmancer exposes host CPU, not process CPU).
- Process-tree aggregate ``Rss``/``Pss`` from ``/proc/<pid>/smaps_rollup`` and
  every descendant ``/proc/<pid>/stat``.
- Host CPU from the aggregate ``cpu`` line of ``/proc/stat``.
- ``MemTotal``/``MemAvailable`` from ``/proc/meminfo``.
- Data-dir filesystem utilisation from ``statvfs``.

We deliberately re-implement the ``/proc`` parsing here instead of importing
``voxmancer.observability`` so the reference cannot share a bug with the code it
is checking. The *definition* of host CPU must match Voxmancer's formula, though,
or the comparison would be meaningless; ``parse_host_cpu_stat`` mirrors it and
says so.

Semantics that matter (documented because they are easy to get wrong):

- ``/api/v1/system`` and ``/metrics`` share one ``SystemSampler``. The host CPU
  gauge is a **delta since the previous sampler call**, so the second endpoint
  hit in a tick measures a sub-millisecond window. This harness always calls
  ``/api/v1/system`` first, treats its CPU as the real per-interval sample, and
  records the ``/metrics`` CPU as explicitly excluded.
- ``process_rss_bytes`` is the API process ``VmRSS``; it is compared to the same
  field read directly.
- ``inference_rss_bytes`` is the sum of ``VmRSS`` of the inference children the
  adapter registered. It is compared to the sum of ``VmRSS`` of *all*
  descendants of the API pid. Non-inference children (a short-lived ``ffmpeg``,
  for instance) inflate the reference, so the comparison only runs while an
  inference is in flight; otherwise both sides are recorded as ``unavailable``
  with a reason, never as ``0``.
- The duration check compares ``/api/v1/stats`` accumulated audio seconds with
  the sum of the independent ``ffprobe`` durations of the clips actually
  submitted.

Tolerances (overridable): 5 % relative for RSS/CPU/memory/disk, plus an absolute
floor for tiny values (1 MiB for bytes, 0.02 for ratios, 0.5 s for durations), so
a near-zero baseline does not turn a few bytes into a 500 % failure.

Artifacts under ``<out>/<run_id>/``: ``manifest.json`` and ``fingerprint.json``
before measuring; ``results/samples.jsonl`` (one line per tick) and
``results/jobs.jsonl`` (one line per submitted job) afterwards; ``summary.json``
with per-metric deviation statistics and pass/fail verdicts. Unknown values are
``null`` with a reason, never a fabricated ``0``.

``--fake`` runs the deterministic fake engine and labels every artifact
``"fake": true``; those numbers are smoke data, never benchmark evidence.

Exit codes: ``0`` when the run finished (recorded failures included), ``2`` for
setup errors (missing audio/binary/model, unhealthy server, non-empty run
directory).

Usage::

    python tools/bench/observability_contrast.py \\
      --binary /path/crispasr --model /path/nano-q4_k.gguf \\
      --audio /path/spanish.wav --jobs 3 --interval-s 1 --duration-s 30 \\
      --out benchmarks/m4/M4-E01 --run-id observability-20261211T120000Z

Attach to a running server instead of starting one::

    python tools/bench/observability_contrast.py \\
      --base-url http://127.0.0.1:8000 --server-pid 12345 \\
      --out benchmarks/m4/M4-E01

No network access is performed; uploads go to the loopback server only.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import platform
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

BENCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = BENCH_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(BENCH_DIR))

import httpx  # noqa: E402
from concurrency import (  # noqa: E402
    ServerHandle,
    SetupError,
    build_server_env,
    parse_prometheus_samples,
    start_server,
    sum_metric,
    wait_healthy,
)
from m4 import gpu_fingerprint  # noqa: E402
from run import cpu_model, mem_total_gib  # noqa: E402

from voxmancer.audio.probe import probe, sha256_file  # noqa: E402
from voxmancer.engines.crispasr import CrispAsrEngine  # noqa: E402

DEFAULT_OUT_ROOT = REPO_ROOT / "benchmarks" / "m4"
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}

# Default tolerances. See the module docstring for why the absolute floors exist.
DEFAULT_RELATIVE_TOLERANCE = 0.05
DEFAULT_ABS_TOL_BYTES = 1024 * 1024
DEFAULT_ABS_TOL_RATIO = 0.02
DEFAULT_ABS_TOL_SECONDS = 0.5
DEFAULT_PASS_FRACTION = 0.95
DEFAULT_ALIGNMENT_TOLERANCE_S = 0.5

#: Absolute paths are not written to artifacts; the server data dir is temporary.
_TEMP_DATA_DIR_MARKER = "<temporary-directory-removed-after-run>"


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #


@dataclass
class RunConfig:
    fake: bool = False
    binary: Path | None = None
    model: Path | None = None
    model_label: str = "nano"
    quant: str = "q4_k"
    threads: int = 4
    language: str = "es"

    audio: Path | None = None
    jobs: int = 3
    job_timeout_s: float = 300.0
    fake_delay_s: float = 0.0
    cpu_spin: bool = False
    spin_s: float = 0.0

    base_url: str | None = None
    api_key: str | None = None
    server_pid: int | None = None

    experiment_id: str = "M4-E01"
    hypothesis: str = "H1"
    out: Path = field(default_factory=lambda: DEFAULT_OUT_ROOT / "M4-E01")
    run_id: str = ""
    port: int = 8098
    interval_s: float = 1.0
    duration_s: float = 30.0
    max_duration_s: float = 900.0
    alignment_tolerance_s: float = DEFAULT_ALIGNMENT_TOLERANCE_S
    relative_tolerance: float = DEFAULT_RELATIVE_TOLERANCE
    abs_tol_bytes: float = DEFAULT_ABS_TOL_BYTES
    abs_tol_ratio: float = DEFAULT_ABS_TOL_RATIO
    abs_tol_seconds: float = DEFAULT_ABS_TOL_SECONDS
    pass_fraction: float = DEFAULT_PASS_FRACTION
    startup_timeout_s: float = 60.0
    shutdown_timeout_s: float = 30.0
    force: bool = False
    notes: str = ""

    @property
    def attach(self) -> bool:
        return self.base_url is not None

    @property
    def should_spin(self) -> bool:
        """A synthetic CPU load is only useful when no real job will run."""
        return self.cpu_spin or (self.fake and self.jobs == 0 and not self.attach)

    @property
    def spin_seconds(self) -> float:
        return self.spin_s if self.spin_s > 0 else self.duration_s


# --------------------------------------------------------------------------- #
# /proc parsers (pure; the reference, independent of voxmancer.observability)
# --------------------------------------------------------------------------- #


def default_clk_tck() -> int:
    try:
        return int(os.sysconf("SC_CLK_TCK"))
    except (ValueError, OSError):  # pragma: no cover - exotic host
        return 100


def _parse_kb_table(text: str) -> dict[str, int]:
    """Parse ``key: <n> kB`` tables (``/proc/*/status``, ``smaps_rollup``, ``meminfo``)."""
    result: dict[str, int] = {}
    for line in text.splitlines():
        key, sep, rest = line.partition(":")
        if not sep:
            continue
        parts = rest.split()
        if not parts:
            continue
        try:
            value = int(parts[0])
        except ValueError:
            continue
        unit = parts[1].lower() if len(parts) > 1 else ""
        result[key.strip()] = value * 1024 if unit == "kb" else value
    return result


def parse_proc_status(text: str) -> dict[str, int]:
    """Parse ``/proc/<pid>/status``; ``VmRSS``/``VmHWM`` and friends become bytes."""
    return _parse_kb_table(text)


def status_memory(text: str) -> tuple[int | None, int | None]:
    """Return ``(VmRSS, VmHWM)`` in bytes from a ``/proc/<pid>/status`` body."""
    values = parse_proc_status(text)
    return values.get("VmRSS"), values.get("VmHWM")


def parse_smaps_rollup(text: str) -> dict[str, int]:
    """Parse ``/proc/<pid>/smaps_rollup``; ``Rss`` and ``Pss`` become bytes."""
    return _parse_kb_table(text)


def parse_meminfo(text: str) -> dict[str, int]:
    """Parse ``/proc/meminfo`` into ``{name: bytes}`` (the kernel reports kB)."""
    return _parse_kb_table(text)


def parse_host_cpu_stat(text: str) -> tuple[float, float] | None:
    """Return ``(total_ticks, idle_ticks)`` for the aggregate ``cpu`` line.

    This mirrors Voxmancer's own formula exactly (``idle`` includes ``iowait``;
    ``guest`` is excluded because it is already part of ``user``) so the two
    numbers answer the *same* question. Only the sampling window differs.
    """
    for line in text.splitlines():
        parts = line.split()
        if not parts or parts[0] != "cpu":
            continue
        try:
            values = [float(token) for token in parts[1:]]
        except ValueError:
            return None
        if len(values) < 4:
            return None
        window = values[:8]
        total = sum(window)
        idle = window[3] + (window[4] if len(window) > 4 else 0.0)
        return total, idle
    return None


def cpu_utilization(
    previous: tuple[float, float] | None,
    current: tuple[float, float] | None,
) -> float | None:
    """Host CPU utilisation over the interval between two ``/proc/stat`` reads."""
    if previous is None or current is None:
        return None
    total_delta = current[0] - previous[0]
    idle_delta = current[1] - previous[1]
    if total_delta <= 0:
        return None
    idle_ratio = min(1.0, max(0.0, idle_delta / total_delta))
    return 1.0 - idle_ratio


def process_cpu_cores(
    jiffies_delta: float | None, wall_s: float | None, clk_tck: int
) -> float | None:
    """Process CPU in cores over a wall window, from a ``utime + stime`` delta."""
    if jiffies_delta is None or wall_s is None or wall_s <= 0 or clk_tck <= 0:
        return None
    return jiffies_delta / clk_tck / wall_s


@dataclass(frozen=True, slots=True)
class ProcStat:
    """The subset of ``/proc/<pid>/stat`` this harness cares about."""

    pid: int
    comm: str
    ppid: int
    utime: int
    stime: int
    rss_pages: int

    @property
    def jiffies(self) -> int:
        return self.utime + self.stime


def parse_proc_stat(text: str) -> ProcStat | None:
    """Parse a ``/proc/<pid>/stat`` body.

    Field 2 (``comm``) is wrapped in parentheses and may itself contain spaces or
    parentheses, so the split is anchored on the first ``(`` and the last ``)``.
    """
    start = text.find("(")
    end = text.rfind(")")
    if start < 0 or end <= start:
        return None
    try:
        pid = int(text[:start].strip())
    except ValueError:
        return None
    comm = text[start + 1 : end]
    rest = text[end + 1 :].split()
    # rest[0] is field 3 (state). Field n (1-based) -> rest[n - 3].
    if len(rest) < 22:
        return None
    try:
        ppid = int(rest[1])
        utime = int(rest[11])
        stime = int(rest[12])
        rss_pages = int(rest[21])
    except (ValueError, IndexError):
        return None
    return ProcStat(pid=pid, comm=comm, ppid=ppid, utime=utime, stime=stime, rss_pages=rss_pages)


# --------------------------------------------------------------------------- #
# Process tree
# --------------------------------------------------------------------------- #


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def read_proc_table(proc_root: Path | str = Path("/proc")) -> dict[int, ProcStat]:
    """Read ``/proc/<pid>/stat`` for every numeric PID under ``proc_root``."""
    root = Path(proc_root)
    table: dict[int, ProcStat] = {}
    try:
        entries = list(root.iterdir())
    except OSError:
        return table
    for entry in entries:
        if not entry.name.isdigit():
            continue
        text = _read_text(entry / "stat")
        if text is None:
            continue
        stat = parse_proc_stat(text)
        if stat is not None:
            table[stat.pid] = stat
    return table


def descendants(proc_root: Path | str = Path("/proc"), root_pid: int | None = None) -> list[int]:
    """All transitive children of ``root_pid`` (excluding ``root_pid``), sorted."""
    if root_pid is None or root_pid <= 0:
        return []
    table = read_proc_table(proc_root)
    children: dict[int, list[int]] = {}
    for pid, stat in table.items():
        children.setdefault(stat.ppid, []).append(pid)
    result: list[int] = []
    seen: set[int] = set()
    stack = list(children.get(root_pid, []))
    while stack:
        pid = stack.pop()
        if pid == root_pid or pid in seen:
            continue
        seen.add(pid)
        result.append(pid)
        stack.extend(children.get(pid, []))
    return sorted(result)


@dataclass(frozen=True, slots=True)
class TreeMemory:
    """Aggregate memory for a process tree.

    ``rss`` sums ``VmRSS`` and therefore double counts shared pages; ``pss``
    divides shared pages proportionally and is the honest tree-wide number.
    ``descendant_rss`` is the part attributable to children only, which is what
    ``inference_rss_bytes`` claims to report.
    """

    rss_bytes: int | None
    pss_bytes: int | None
    root_rss_bytes: int | None
    descendant_rss_bytes: int | None
    processes: int
    pids: tuple[int, ...]


def aggregate_tree_memory(
    proc_root: Path | str = Path("/proc"), root_pid: int | None = None
) -> TreeMemory:
    """Sum ``VmRSS``/``Pss`` over ``root_pid`` and its descendants.

    A process that exits mid-walk is skipped silently: a sampler must never fail
    because a child disappeared. ``None`` components mean "nothing readable".
    """
    if root_pid is None or root_pid <= 0:
        return TreeMemory(None, None, None, None, 0, ())
    pids = (root_pid, *descendants(proc_root, root_pid))
    root = Path(proc_root)
    root_rss: int | None = None
    descendant_total = 0
    descendant_found = False
    pss_total = 0
    pss_found = False
    counted = 0
    for pid in pids:
        status = _read_text(root / str(pid) / "status")
        if status is not None:
            rss, _hwm = status_memory(status)
            if rss is not None:
                counted += 1
                if pid == root_pid:
                    root_rss = rss
                else:
                    descendant_total += rss
                    descendant_found = True
        rollup = _read_text(root / str(pid) / "smaps_rollup")
        if rollup is not None:
            pss = parse_smaps_rollup(rollup).get("Pss")
            if pss is not None:
                pss_total += pss
                pss_found = True
    rss_total: int | None = None
    if root_rss is not None or descendant_found:
        rss_total = (root_rss or 0) + (descendant_total if descendant_found else 0)
    return TreeMemory(
        rss_bytes=rss_total,
        pss_bytes=pss_total if pss_found else None,
        root_rss_bytes=root_rss,
        descendant_rss_bytes=descendant_total if descendant_found else None,
        processes=counted,
        pids=pids,
    )


def classify_tree_memory(proc_root: Path | str, pids: Iterable[int]) -> dict[str, int | None]:
    """Split descendant RSS into engine, ffmpeg/ffprobe and other.

    Classification uses ``/proc/<pid>/comm`` only, so it mirrors what an
    operator sees in ``ps`` and does not depend on Voxmancer's registry.
    """
    root = Path(proc_root)
    engine = 0
    ffmpeg = 0
    other = 0
    seen_engine = False
    seen_ffmpeg = False
    seen_other = False
    for pid in pids:
        status = _read_text(root / str(pid) / "status")
        if status is None:
            continue
        rss, _hwm = status_memory(status)
        if rss is None:
            continue
        comm = (_read_text(root / str(pid) / "comm") or "").strip().lower()
        if "crispasr" in comm:
            engine += rss
            seen_engine = True
        elif comm in {"ffmpeg", "ffprobe"}:
            ffmpeg += rss
            seen_ffmpeg = True
        else:
            other += rss
            seen_other = True
    return {
        "engine_rss_bytes": engine if seen_engine else None,
        "ffmpeg_rss_bytes": ffmpeg if seen_ffmpeg else None,
        "other_rss_bytes": other if seen_other else None,
    }


def dir_total_bytes(path: Path | str | None) -> int | None:
    """Recursively sum file sizes under ``path``; ``None`` if it cannot be read."""
    if path is None:
        return None
    root = Path(path)
    total = 0
    found = False
    try:
        for dirpath, _dirs, files in os.walk(root):
            for name in files:
                try:
                    total += (Path(dirpath) / name).stat().st_size
                except OSError:
                    continue
                found = True
    except OSError:
        return None
    return total if found else 0


# --------------------------------------------------------------------------- #
# Independent sampler
# --------------------------------------------------------------------------- #


@dataclass
class IndependentSampler:
    """Reads the reference values from ``/proc`` and holds the window state.

    ``snapshot()`` is stateful: host CPU and process CPU are deltas between two
    consecutive calls, so the first snapshot can only report ``None`` for them.
    """

    proc_root: Path = Path("/proc")
    api_pid: int | None = None
    data_dir: Path | None = None
    clk_tck: int = field(default_factory=default_clk_tck)

    _prev_host: tuple[float, float] | None = field(default=None, init=False, repr=False)
    _prev_api_jiffies: int | None = field(default=None, init=False, repr=False)
    _prev_t: float | None = field(default=None, init=False, repr=False)

    def snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        wall_s = None if self._prev_t is None else now - self._prev_t

        host_text = _read_text(Path(self.proc_root) / "stat")
        host = parse_host_cpu_stat(host_text) if host_text is not None else None
        host_window = cpu_utilization(self._prev_host, host)

        meminfo_text = _read_text(Path(self.proc_root) / "meminfo")
        meminfo = parse_meminfo(meminfo_text) if meminfo_text is not None else {}

        api = self._sample_api_process(wall_s)
        tree = self._sample_tree()

        snapshot = {
            "t_monotonic": now,
            "wall_utc": _utc_iso(),
            "host_cpu_utilization_window": host_window,
            "host_cpu_total_ticks": None if host is None else host[0],
            "host_cpu_idle_ticks": None if host is None else host[1],
            "memory_total_bytes": meminfo.get("MemTotal"),
            "memory_available_bytes": meminfo.get("MemAvailable"),
            "api": api,
            "tree": {
                "rss_bytes": tree.rss_bytes,
                "pss_bytes": tree.pss_bytes,
                "descendant_rss_bytes": tree.descendant_rss_bytes,
                "processes": tree.processes,
                "descendant_pids": [pid for pid in tree.pids if pid != self.api_pid],
                **classify_tree_memory(
                    self.proc_root,
                    [pid for pid in tree.pids if pid != self.api_pid],
                ),
            },
            "disk_utilization": self._disk_utilization(),
            "data_dir_bytes_total": dir_total_bytes(self.data_dir),
        }

        self._prev_host = host
        self._prev_t = now
        if api["jiffies"] is not None:
            self._prev_api_jiffies = api["jiffies"]
        return snapshot

    def _sample_api_process(self, wall_s: float | None) -> dict[str, Any]:
        api: dict[str, Any] = {
            "pid": self.api_pid,
            "rss_bytes": None,
            "hwm_bytes": None,
            "jiffies": None,
            "process_cpu_cores_window": None,
        }
        if self.api_pid is None or self.api_pid <= 0:
            return api
        root = Path(self.proc_root)
        status = _read_text(root / str(self.api_pid) / "status")
        if status is not None:
            rss, hwm = status_memory(status)
            api["rss_bytes"] = rss
            api["hwm_bytes"] = hwm
        stat_text = _read_text(root / str(self.api_pid) / "stat")
        if stat_text is not None:
            stat = parse_proc_stat(stat_text)
            if stat is not None:
                api["jiffies"] = stat.jiffies
                if self._prev_api_jiffies is not None:
                    api["process_cpu_cores_window"] = process_cpu_cores(
                        stat.jiffies - self._prev_api_jiffies, wall_s, self.clk_tck
                    )
        return api

    def _sample_tree(self) -> TreeMemory:
        return aggregate_tree_memory(self.proc_root, self.api_pid)

    def memory_snapshot(self) -> dict[str, Any]:
        """Memory-only reference read for the post-/metrics window.

        Calling ``snapshot()`` again would advance the host-CPU delta and break
        the next tick's window. This read intentionally touches only memory.
        """
        root = Path(self.proc_root)
        api: dict[str, Any] = {"rss_bytes": None, "hwm_bytes": None}
        if self.api_pid:
            status = _read_text(root / str(self.api_pid) / "status")
            if status is not None:
                rss, hwm = status_memory(status)
                api = {"rss_bytes": rss, "hwm_bytes": hwm}
        meminfo_text = _read_text(root / "meminfo")
        meminfo = parse_meminfo(meminfo_text) if meminfo_text is not None else {}
        tree = aggregate_tree_memory(self.proc_root, self.api_pid)
        return {
            "memory_total_bytes": meminfo.get("MemTotal"),
            "memory_available_bytes": meminfo.get("MemAvailable"),
            "api": api,
            "tree": {
                "rss_bytes": tree.rss_bytes,
                "pss_bytes": tree.pss_bytes,
                "descendant_rss_bytes": tree.descendant_rss_bytes,
                "processes": tree.processes,
                "descendant_pids": [pid for pid in tree.pids if pid != self.api_pid],
                **classify_tree_memory(
                    self.proc_root, [pid for pid in tree.pids if pid != self.api_pid]
                ),
            },
        }

    def _disk_utilization(self) -> float | None:
        if self.data_dir is None:
            return None
        try:
            usage = shutil.disk_usage(self.data_dir)
        except OSError:
            return None
        return usage.used / usage.total if usage.total else None


# --------------------------------------------------------------------------- #
# Deviation and tolerance maths (pure)
# --------------------------------------------------------------------------- #


def as_number(value: Any) -> float | None:
    """Coerce a JSON leaf to a finite float or ``None``; never invent a value."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def get_path(payload: Any, dotted: str) -> Any:
    """Walk ``a.b.c`` through nested dicts, returning ``None`` on any gap."""
    current = payload
    for part in dotted.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
        if current is None:
            return None
    return current


def deviation(voxmancer: float | None, independent: float | None) -> dict[str, float | None]:
    """Absolute and relative deviation, using the independent value as reference."""
    if voxmancer is None or independent is None:
        return {"absolute": None, "relative": None}
    absolute = abs(voxmancer - independent)
    if independent != 0:
        relative = absolute / abs(independent)
    else:
        relative = 0.0 if absolute == 0 else None
    return {"absolute": absolute, "relative": relative}


def tolerance_limit(independent: float | None, rel_tol: float, abs_tol: float) -> float:
    """The allowed absolute deviation: ``max(absolute floor, rel_tol * reference)``."""
    if independent is None:
        return abs_tol
    return max(abs_tol, rel_tol * abs(independent))


def within_tolerance(
    absolute_deviation: float | None,
    independent: float | None,
    rel_tol: float,
    abs_tol: float,
) -> bool:
    if absolute_deviation is None:
        return False
    return absolute_deviation <= tolerance_limit(independent, rel_tol, abs_tol)


def percentile(values: Iterable[float], fraction: float) -> float | None:
    """Inclusive-interpolation percentile (same definition as ``run.percentile``)."""
    ordered = sorted(values)
    if not ordered:
        return None
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def summary_stats(values: Iterable[float]) -> dict[str, float | int | None]:
    """n/mean/median/p95/max for a list of deviations."""
    data = list(values)
    if not data:
        return {"n": 0, "mean": None, "median": None, "p95": None, "max": None}
    return {
        "n": len(data),
        "mean": round(sum(data) / len(data), 6),
        "median": round(float(percentile(data, 0.50)), 6),  # type: ignore[arg-type]
        "p95": round(float(percentile(data, 0.95)), 6),  # type: ignore[arg-type]
        "max": round(max(data), 6),
    }


def spread(values: Iterable[float | None]) -> float | None:
    """Max minus min of the present values; ``None`` with fewer than two samples.

    Used as the uncertainty envelope for a volatile metric (``MemAvailable``):
    if the two instants we can read differ by *X*, then any value the server read
    between them is at most *X* away from our reference under a monotonic move.
    """
    present = [value for value in values if value is not None]
    if len(present) < 2:
        return None
    return max(present) - min(present)


def meminfo_available_bytes(proc_root: Path | str = Path("/proc")) -> int | None:
    """Read just ``MemAvailable`` from ``/proc/meminfo`` (cheap bracketing read)."""
    text = _read_text(Path(proc_root) / "meminfo")
    if text is None:
        return None
    value = parse_meminfo(text).get("MemAvailable")
    return None if value is None else value


# --------------------------------------------------------------------------- #
# Metric definitions and per-metric analysis
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class MetricDefinition:
    """One Voxmancer-vs-independent comparison and what it actually means."""

    key: str
    vox_path: str
    indep_path: str
    unit: str
    description: str
    limitation: str
    rel_tol: float
    abs_tol: float
    kind: str = "tolerance"  # "tolerance" | "informational" | "excluded"
    note: str = ""
    unavailable_hint: str = ""
    uncertainty_path: str = ""


def metric_definitions(cfg: RunConfig) -> list[MetricDefinition]:
    rel = cfg.relative_tolerance
    return [
        MetricDefinition(
            key="system.process_rss_bytes",
            vox_path="voxmancer_system.process_rss_bytes",
            indep_path="independent_after_system.api.rss_bytes",
            unit="bytes",
            description=(
                "API process VmRSS reported by /api/v1/system vs VmRSS from /proc/<api_pid>/status"
            ),
            limitation=("reads happen a few milliseconds apart; RSS can move by a few pages"),
            rel_tol=rel,
            abs_tol=cfg.abs_tol_bytes,
        ),
        MetricDefinition(
            key="metrics.process_rss_bytes",
            vox_path="voxmancer_metrics.process_rss_bytes",
            indep_path="independent_after_metrics.api.rss_bytes",
            unit="bytes",
            description=(
                "voxmancer_process_resident_memory_bytes vs VmRSS from /proc/<api_pid>/status"
            ),
            limitation="the /metrics scrape samples the host again right before serialising",
            rel_tol=rel,
            abs_tol=cfg.abs_tol_bytes,
        ),
        MetricDefinition(
            key="system.cpu_utilization",
            vox_path="voxmancer_system.cpu_utilization",
            indep_path="independent.host_cpu_utilization_window",
            unit="ratio",
            description=(
                "Host CPU ratio reported by /api/v1/system vs the same /proc/stat "
                "delta computed over the inter-tick window"
            ),
            limitation=(
                "both are deltas; the sampler window is [previous tick, this tick] and "
                "the reference window is [previous independent read, this independent "
                "read], offset by one HTTP round trip"
            ),
            rel_tol=rel,
            abs_tol=cfg.abs_tol_ratio,
        ),
        MetricDefinition(
            key="metrics.cpu_utilization",
            vox_path="voxmancer_metrics.cpu_utilization",
            indep_path="independent.host_cpu_utilization_window",
            unit="ratio",
            description="voxmancer_system_cpu_utilization_ratio",
            limitation=(
                "/api/v1/system is sampled first every tick, so by the time /metrics is "
                "read the shared SystemSampler has advanced and the /metrics CPU delta "
                "covers a sub-millisecond window"
            ),
            rel_tol=rel,
            abs_tol=cfg.abs_tol_ratio,
            kind="excluded",
            note="shared_sampler_degenerate_window",
        ),
        MetricDefinition(
            key="system.inference_rss_bytes",
            vox_path="voxmancer_system.inference_rss_bytes",
            indep_path="independent_after_system.tree.engine_rss_bytes",
            unit="bytes",
            description=(
                "Sum of VmRSS of registered inference children vs sum of VmRSS of "
                "descendants whose comm is crispasr"
            ),
            limitation=(
                "classification uses comm, so a renamed engine binary would not match; "
                "with no inference child Voxmancer reports null and both sides are "
                "recorded as unavailable, never 0"
            ),
            rel_tol=rel,
            abs_tol=cfg.abs_tol_bytes,
            note="compare only while an inference is in flight; ffmpeg is excluded",
            unavailable_hint="no_active_inference_process",
        ),
        MetricDefinition(
            key="metrics.inference_rss_bytes",
            vox_path="voxmancer_metrics.inference_rss_bytes",
            indep_path="independent_after_metrics.tree.engine_rss_bytes",
            unit="bytes",
            description=("voxmancer_inference_resident_memory_bytes vs crispasr descendant VmRSS"),
            limitation="same as system.inference_rss_bytes",
            rel_tol=rel,
            abs_tol=cfg.abs_tol_bytes,
            unavailable_hint="no_active_inference_process",
        ),
        MetricDefinition(
            key="system.pipeline_rss_bytes",
            vox_path="voxmancer_system.pipeline_rss_bytes",
            indep_path="independent_after_system.tree.descendant_rss_bytes",
            unit="bytes",
            description=(
                "Sum of VmRSS of all API descendants vs the same descendant sum from /proc"
            ),
            limitation=(
                "the API walk and the independent walk read /proc a few milliseconds "
                "apart; a short-lived helper can appear in only one of them"
            ),
            rel_tol=rel,
            abs_tol=cfg.abs_tol_bytes,
            unavailable_hint="no_child_processes",
        ),
        MetricDefinition(
            key="system.ffmpeg_rss_bytes",
            vox_path="voxmancer_system.ffmpeg_rss_bytes",
            indep_path="independent_after_system.tree.ffmpeg_rss_bytes",
            unit="bytes",
            description=("Sum of VmRSS of ffmpeg/ffprobe children vs the same classified sum"),
            limitation=(
                "ffmpeg/ffprobe are short-lived; samples where neither side saw one are "
                "recorded as unavailable and do not count as a pass"
            ),
            rel_tol=rel,
            abs_tol=cfg.abs_tol_bytes,
            unavailable_hint="no_active_ffmpeg_process",
        ),
        MetricDefinition(
            key="system.memory_available_bytes",
            vox_path="voxmancer_system.memory.available_bytes",
            indep_path="independent.memory_available_bytes",
            unit="bytes",
            description="/api/v1/system memory.available_bytes vs MemAvailable from /proc/meminfo",
            limitation=(
                "MemAvailable is a live kernel estimate that moves by hundreds of MB in "
                "tens of milliseconds on a loaded host; a pair also passes when the "
                "deviation is no larger than the host's own movement across the request "
                "window (the uncertainty envelope)"
            ),
            rel_tol=rel,
            abs_tol=cfg.abs_tol_bytes,
            uncertainty_path="independent.memory_available_uncertainty_bytes",
        ),
        MetricDefinition(
            key="metrics.memory_available_bytes",
            vox_path="voxmancer_metrics.memory_available_bytes",
            indep_path="independent_after_metrics.memory_available_bytes",
            unit="bytes",
            description="voxmancer_system_memory_available_bytes vs MemAvailable",
            limitation="same as system.memory_available_bytes",
            rel_tol=rel,
            abs_tol=cfg.abs_tol_bytes,
            uncertainty_path="independent.memory_available_uncertainty_bytes",
        ),
        MetricDefinition(
            key="system.memory_total_bytes",
            vox_path="voxmancer_system.memory.total_bytes",
            indep_path="independent.memory_total_bytes",
            unit="bytes",
            description="/api/v1/system memory.total_bytes vs MemTotal from /proc/meminfo",
            limitation="MemTotal is constant; this is a consistency check",
            rel_tol=0.0,
            abs_tol=cfg.abs_tol_bytes,
        ),
        MetricDefinition(
            key="metrics.memory_total_bytes",
            vox_path="voxmancer_metrics.memory_total_bytes",
            indep_path="independent_after_metrics.memory_total_bytes",
            unit="bytes",
            description="voxmancer_system_memory_total_bytes vs MemTotal",
            limitation="MemTotal is constant; this is a consistency check",
            rel_tol=0.0,
            abs_tol=cfg.abs_tol_bytes,
        ),
        MetricDefinition(
            key="system.disk_utilization",
            vox_path="voxmancer_system.disk.utilization",
            indep_path="independent.disk_utilization",
            unit="ratio",
            description=("/api/v1/system disk.utilization vs statvfs of the same data directory"),
            limitation=(
                "both call statvfs; this is a consistency check, and it is unavailable in "
                "attach mode because the server data directory is unknown"
            ),
            rel_tol=rel,
            abs_tol=cfg.abs_tol_ratio,
        ),
        MetricDefinition(
            key="metrics.disk_utilization",
            vox_path="voxmancer_metrics.disk_utilization",
            indep_path="independent.disk_utilization",
            unit="ratio",
            description='voxmancer_disk_utilization_ratio{path="data"} vs statvfs',
            limitation="same as system.disk_utilization",
            rel_tol=rel,
            abs_tol=cfg.abs_tol_ratio,
        ),
        MetricDefinition(
            key="metrics.data_dir_bytes_total",
            vox_path="voxmancer_metrics.data_dir_bytes_total",
            indep_path="independent.data_dir_bytes_total",
            unit="bytes",
            description='voxmancer_data_dir_bytes{kind="total"} vs an independent walk',
            limitation=(
                "Voxmancer caches the data-dir walk for 10 s, so it can lag the reference; "
                "informational only, not a pass/fail gate"
            ),
            rel_tol=0.2,
            abs_tol=2 * cfg.abs_tol_bytes,
            kind="informational",
            note="sampler_cache_ttl_10s",
        ),
    ]


_TREE_STABILITY_FIELD = {
    "inference_rss_bytes": "engine_rss_bytes",
    "pipeline_rss_bytes": "descendant_rss_bytes",
    "ffmpeg_rss_bytes": "ffmpeg_rss_bytes",
}


def _window_is_stable(sample: dict[str, Any], key: str) -> bool:
    """False when a short-lived process appears/disappears between the two reads.

    A process-tree RSS number is not a point value: the engine or ffmpeg can
    start or exit between the independent read and the API response. Such a
    pair is reported as an unstable window, not as a metric error.
    """
    field = next(
        (value for suffix, value in _TREE_STABILITY_FIELD.items() if key.endswith(suffix)),
        None,
    )
    if field is None:
        return True
    before = as_number(get_path(sample, f"independent.tree.{field}"))
    after_path = (
        "independent_after_metrics" if key.startswith("metrics.") else "independent_after_system"
    )
    after = as_number(get_path(sample, f"{after_path}.tree.{field}"))
    if before is None or after is None:
        return True
    if before == 0 and after == 0:
        return True
    return abs(after - before) / max(abs(before), abs(after)) <= 0.05


def collect_pairs(
    samples: Iterable[dict[str, Any]], definition: MetricDefinition
) -> tuple[list[tuple[float | None, float | None, float | None]], int]:
    """Per-sample ``(voxmancer, independent, uncertainty)`` triples plus unaligned count."""
    pairs: list[tuple[float | None, float | None, float | None]] = []
    unaligned = 0
    for sample in samples:
        if sample.get("aligned") is False or not _window_is_stable(sample, definition.key):
            unaligned += 1
            continue
        vox = as_number(get_path(sample, definition.vox_path))
        indep = as_number(get_path(sample, definition.indep_path))
        uncertainty = None
        if definition.uncertainty_path:
            uncertainty = as_number(get_path(sample, definition.uncertainty_path))
        pairs.append((vox, indep, uncertainty))
    return pairs, unaligned


def _unavailable_reason(
    definition: MetricDefinition, missing_vox: int, missing_indep: int, both_missing: int
) -> str:
    if missing_vox and missing_indep:
        base = "voxmancer_and_independent_unavailable"
    elif missing_vox:
        base = "voxmancer_unavailable"
    elif missing_indep:
        base = "independent_unavailable"
    else:
        base = "no_samples"
    if definition.unavailable_hint:
        return f"{base}: {definition.unavailable_hint}"
    return base


def analyze_metric(
    definition: MetricDefinition,
    pairs: list[tuple[float | None, float | None, float | None]],
    *,
    pass_fraction: float,
    unaligned: int = 0,
) -> dict[str, Any]:
    """Turn per-sample pairs into deviation statistics and a tolerance verdict."""
    valid = [
        (vox, indep, uncertainty)
        for vox, indep, uncertainty in pairs
        if vox is not None and indep is not None
    ]
    missing_vox = sum(1 for vox, indep, _ in pairs if vox is None and indep is not None)
    missing_indep = sum(1 for vox, indep, _ in pairs if indep is None and vox is not None)
    both_missing = sum(1 for vox, indep, _ in pairs if vox is None and indep is None)

    entry: dict[str, Any] = {
        "key": definition.key,
        "kind": definition.kind,
        "unit": definition.unit,
        "description": definition.description,
        "limitation": definition.limitation,
        "note": definition.note or None,
        "tolerance": {"relative": definition.rel_tol, "absolute": definition.abs_tol},
        "samples_total": len(pairs),
        "samples_unaligned": unaligned,
        "missing_voxmancer": missing_vox,
        "missing_independent": missing_indep,
        "both_missing": both_missing,
    }

    if definition.kind == "excluded":
        entry["status"] = "excluded"
        entry["excluded_reason"] = definition.note or "excluded"
        entry["unavailable_reason"] = None
        entry["n"] = 0
        return entry

    if not valid:
        entry["status"] = "unavailable"
        entry["n"] = 0
        entry["unavailable_reason"] = _unavailable_reason(
            definition, missing_vox, missing_indep, both_missing
        )
        entry["abs_deviation"] = summary_stats([])
        entry["rel_deviation"] = summary_stats([])
        entry["verdict"] = None
        return entry

    abs_deviations: list[float] = []
    rel_deviations: list[float] = []
    within: list[bool] = []
    within_host_churn = 0
    for vox, indep, uncertainty in valid:
        dev = deviation(vox, indep)
        assert dev["absolute"] is not None
        abs_deviations.append(dev["absolute"])
        if dev["relative"] is not None:
            rel_deviations.append(dev["relative"])
        ok = within_tolerance(dev["absolute"], indep, definition.rel_tol, definition.abs_tol)
        if not ok and uncertainty is not None and dev["absolute"] <= uncertainty:
            # The server read a volatile metric somewhere between our two reads;
            # a move no larger than the host's own movement across the window is
            # explained by the host, not by Voxmancer reading the wrong source.
            ok = True
            within_host_churn += 1
        within.append(ok)

    fraction = sum(1 for flag in within if flag) / len(within)
    entry["status"] = "measured"
    entry["n"] = len(valid)
    entry["unavailable_reason"] = None
    entry["abs_deviation"] = summary_stats(abs_deviations)
    entry["rel_deviation"] = summary_stats(rel_deviations)
    entry["verdict"] = {
        "within_tolerance_count": int(sum(1 for flag in within if flag)),
        "within_host_uncertainty_count": within_host_churn,
        "n": len(within),
        "within_tolerance_fraction": round(fraction, 6),
        "pass_fraction_threshold": pass_fraction,
        "pass": fraction >= pass_fraction,
        "strict_pass": all(within),
    }
    return entry


# --------------------------------------------------------------------------- #
# Analysis driver
# --------------------------------------------------------------------------- #


def analyze_samples(
    samples: list[dict[str, Any]],
    *,
    definitions: list[MetricDefinition],
    pass_fraction: float,
) -> dict[str, Any]:
    """Analyze every metric and compute an overall verdict."""
    metrics: dict[str, Any] = {}
    for definition in definitions:
        pairs, unaligned = collect_pairs(samples, definition)
        metrics[definition.key] = analyze_metric(
            definition, pairs, pass_fraction=pass_fraction, unaligned=unaligned
        )
    return metrics


def overall_verdict(metrics: dict[str, Any]) -> dict[str, Any]:
    """Aggregate pass/fail across tolerance metrics; unavailable is surfaced, not hidden."""
    tolerance = [m for m in metrics.values() if m["kind"] == "tolerance"]
    measured = [m for m in tolerance if m["status"] == "measured"]
    failed = [m["key"] for m in measured if not m["verdict"]["pass"]]
    unavailable = [m["key"] for m in tolerance if m["status"] == "unavailable"]
    if failed:
        verdict = "fail"
    elif unavailable:
        verdict = "pass_with_unavailable"
    elif measured:
        verdict = "pass"
    else:
        verdict = "no_data"
    return {
        "tolerance_metrics": len(tolerance),
        "measured": len(measured),
        "passed": len(measured) - len(failed),
        "failed": failed,
        "unavailable": unavailable,
        "pass": not failed and bool(measured),
        "verdict": verdict,
    }


def analyze_duration(
    *,
    before_audio_seconds: float | None,
    after_audio_seconds: float | None,
    completed_jobs: int,
    probed_duration_s: float | None,
    cfg: RunConfig,
) -> dict[str, Any]:
    """Compare accumulated audio seconds against independent clip durations."""
    definition = MetricDefinition(
        key="duration.audio_seconds_total",
        vox_path="",
        indep_path="",
        unit="seconds",
        description=(
            "Delta of /api/v1/stats audio_seconds vs sum of the independently probed "
            "durations of the clips submitted"
        ),
        limitation=(
            "uses a delta over the run window so pre-existing jobs do not count; a "
            "concurrent job from another client would"
        ),
        rel_tol=cfg.relative_tolerance,
        abs_tol=cfg.abs_tol_seconds,
    )
    if probed_duration_s is None or completed_jobs <= 0:
        reason = "no_audio_or_no_completed_job" if completed_jobs <= 0 else "audio_duration_unknown"
        return analyze_metric(definition, [(None, None, None)], pass_fraction=cfg.pass_fraction) | {
            "unavailable_reason": reason
        }
    if before_audio_seconds is None or after_audio_seconds is None:
        return analyze_metric(definition, [(None, None, None)], pass_fraction=cfg.pass_fraction)
    vox = after_audio_seconds - before_audio_seconds
    indep = completed_jobs * probed_duration_s
    return analyze_metric(definition, [(vox, indep, None)], pass_fraction=cfg.pass_fraction)


# --------------------------------------------------------------------------- #
# Server lifecycle (reuses the concurrency harness helpers)
# --------------------------------------------------------------------------- #


def _probe_engine(cfg: RunConfig) -> tuple[str, str]:
    if cfg.fake:
        return "fake", "fake"
    if cfg.binary is None or cfg.model is None:
        return "crispasr-cli", "unknown"
    engine = CrispAsrEngine(
        binary=Path(cfg.binary),
        model_path=Path(cfg.model),
        model_id=cfg.model_label,
        threads=cfg.threads,
    )
    try:
        return engine.id, engine.version()
    except Exception:  # noqa: BLE001 - a version probe must never abort the run
        return engine.id, "unknown"


# --------------------------------------------------------------------------- #
# HTTP sampling
# --------------------------------------------------------------------------- #


def _gauge(samples: list[tuple[str, dict[str, str], float]], name: str) -> float | None:
    for sample_name, _labels, value in samples:
        if sample_name == name:
            return as_number(value)
    return None


def _labelled_gauge(
    samples: list[tuple[str, dict[str, str], float]], name: str, labels: dict[str, str]
) -> float | None:
    for sample_name, sample_labels, value in samples:
        if sample_name != name:
            continue
        if all(sample_labels.get(key) == expected for key, expected in labels.items()):
            return as_number(value)
    return None


def _metrics_availability(
    samples: list[tuple[str, dict[str, str], float]],
) -> dict[str, int]:
    availability: dict[str, int] = {}
    for sample_name, labels, value in samples:
        if sample_name != "voxmancer_metric_available":
            continue
        metric = labels.get("metric")
        if metric is None:
            continue
        number = as_number(value)
        if number is not None:
            availability[metric] = int(number)
    return availability


def _system_payload(payload: dict[str, Any], t_monotonic: float) -> dict[str, Any]:
    resources = payload.get("resources") or {}
    memory = resources.get("memory") or {}
    disk = resources.get("disk") or {}
    return {
        "t_monotonic": t_monotonic,
        "cpu_utilization": as_number(resources.get("cpu_utilization")),
        "process_rss_bytes": as_number(resources.get("process_rss_bytes")),
        "inference_rss_bytes": as_number(resources.get("inference_rss_bytes")),
        "pipeline_rss_bytes": as_number(resources.get("pipeline_rss_bytes")),
        "ffmpeg_rss_bytes": as_number(resources.get("ffmpeg_rss_bytes")),
        "memory": {
            "total_bytes": as_number(memory.get("total_bytes")),
            "available_bytes": as_number(memory.get("available_bytes")),
        },
        "disk": {"utilization": as_number(disk.get("utilization"))},
        "availability": resources.get("available") or {},
        "unavailable_reason": resources.get("unavailable_reason") or {},
    }


def _metrics_payload(text: str, t_monotonic: float) -> dict[str, Any]:
    parsed = parse_prometheus_samples(text)
    return {
        "t_monotonic": t_monotonic,
        "cpu_utilization": _gauge(parsed, "voxmancer_system_cpu_utilization_ratio"),
        "process_rss_bytes": _gauge(parsed, "voxmancer_process_resident_memory_bytes"),
        "inference_rss_bytes": _gauge(parsed, "voxmancer_inference_resident_memory_bytes"),
        "memory_available_bytes": _gauge(parsed, "voxmancer_system_memory_available_bytes"),
        "memory_total_bytes": _gauge(parsed, "voxmancer_system_memory_total_bytes"),
        "disk_utilization": _labelled_gauge(
            parsed, "voxmancer_disk_utilization_ratio", {"path": "data"}
        ),
        "data_dir_bytes_total": _labelled_gauge(
            parsed, "voxmancer_data_dir_bytes", {"kind": "total"}
        ),
        "inference_in_flight": sum_metric(parsed, "voxmancer_inference_in_flight"),
        "job_duration_seconds_sum": sum_metric(parsed, "voxmancer_job_duration_seconds_sum"),
        "job_duration_seconds_count": sum_metric(parsed, "voxmancer_job_duration_seconds_count"),
        "availability": _metrics_availability(parsed),
    }


async def sample_tick(
    client: httpx.AsyncClient,
    sampler: IndependentSampler,
    tick: int,
    *,
    alignment_tolerance_s: float,
) -> dict[str, Any]:
    """One tick: independent snapshot first, then /api/v1/system, then /metrics.

    ``MemAvailable`` is read again after each endpoint so the sample carries an
    uncertainty envelope: the spread of the bracketing reads bounds how far the
    kernel value moved while the server was reading it.
    """
    independent = sampler.snapshot()
    memory_reads: list[int | None] = [independent.get("memory_available_bytes")]
    record: dict[str, Any] = {
        "tick": tick,
        "wall_utc": _utc_iso(),
        "independent": independent,
        "voxmancer_system": None,
        "voxmancer_metrics": None,
        "errors": [],
        "alignment_delay_s": None,
        "aligned": None,
    }

    try:
        response = await client.get("/api/v1/system")
        response.raise_for_status()
        record["voxmancer_system"] = _system_payload(response.json(), time.monotonic())
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        record["errors"].append(
            {"endpoint": "/api/v1/system", "error": f"{type(exc).__name__}: {exc}"}
        )
    memory_reads.append(meminfo_available_bytes(sampler.proc_root))
    record["independent_after_system"] = sampler.memory_snapshot()

    try:
        response = await client.get("/metrics")
        response.raise_for_status()
        record["voxmancer_metrics"] = _metrics_payload(response.text, time.monotonic())
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        record["errors"].append({"endpoint": "/metrics", "error": f"{type(exc).__name__}: {exc}"})
    memory_reads.append(meminfo_available_bytes(sampler.proc_root))
    record["independent_after_metrics"] = sampler.memory_snapshot()

    independent["memory_available_reads_bytes"] = memory_reads
    independent["memory_available_uncertainty_bytes"] = spread(memory_reads)

    timestamps = [
        payload["t_monotonic"]
        for payload in (record["voxmancer_system"], record["voxmancer_metrics"])
        if payload is not None
    ]
    if timestamps:
        delay = max(abs(stamp - independent["t_monotonic"]) for stamp in timestamps)
        record["alignment_delay_s"] = delay
        record["aligned"] = delay <= alignment_tolerance_s
    return record


async def _collect_samples(
    client: httpx.AsyncClient,
    sampler: IndependentSampler,
    cfg: RunConfig,
    samples: list[dict[str, Any]],
    stop: asyncio.Event,
) -> None:
    tick = 0
    next_at = time.monotonic()
    while not stop.is_set():
        record = await sample_tick(
            client, sampler, tick, alignment_tolerance_s=cfg.alignment_tolerance_s
        )
        samples.append(record)
        tick += 1
        next_at += cfg.interval_s
        sleep_for = max(0.02, next_at - time.monotonic())
        try:
            await asyncio.wait_for(stop.wait(), timeout=sleep_for)
        except TimeoutError:
            continue


# --------------------------------------------------------------------------- #
# Workload
# --------------------------------------------------------------------------- #


def make_job_record(*, index: int, fake: bool = False, job_id: str | None = None) -> dict[str, Any]:
    return {
        "index": index,
        "fake": fake,
        "job_id": job_id,
        "status": "failed",
        "http_status": None,
        "client_wall_s": None,
        "audio_duration_s": None,
        "rtf": None,
        "created_at": None,
        "finished_at": None,
        "error_code": None,
        "error_reason": None,
    }


async def run_one_job(
    client: httpx.AsyncClient,
    cfg: RunConfig,
    *,
    index: int,
    audio_bytes: bytes,
    audio_name: str,
) -> dict[str, Any]:
    """Submit one job and poll it to a terminal state, recording client wall time."""
    started = time.perf_counter()
    record = make_job_record(index=index, fake=cfg.fake)
    files = {"file": (audio_name, audio_bytes, "audio/wav")}
    data = {"language": cfg.language, "word_timestamps": "true"}
    try:
        response = await client.post("/api/v1/jobs", files=files, data=data)
    except httpx.HTTPError as exc:
        record["error_code"] = "client_error"
        record["error_reason"] = f"{type(exc).__name__}: {exc}"
        record["client_wall_s"] = round(time.perf_counter() - started, 4)
        return record
    record["http_status"] = response.status_code
    if response.status_code != 202:
        record["error_code"] = f"http_{response.status_code}"
        record["error_reason"] = response.text[:500]
        record["client_wall_s"] = round(time.perf_counter() - started, 4)
        return record
    try:
        job_id = str(response.json()["id"])
    except (ValueError, KeyError, TypeError) as exc:
        record["error_code"] = "invalid_response"
        record["error_reason"] = f"{type(exc).__name__}: {exc}"
        record["client_wall_s"] = round(time.perf_counter() - started, 4)
        return record
    record["job_id"] = job_id
    deadline = started + cfg.job_timeout_s
    while True:
        try:
            status_response = await client.get(f"/api/v1/jobs/{job_id}")
            status_response.raise_for_status()
            payload = status_response.json()
        except (httpx.HTTPError, ValueError):
            payload = None
        if isinstance(payload, dict):
            status = str(payload.get("status"))
            if status in TERMINAL_STATUSES:
                record["status"] = status
                record["audio_duration_s"] = payload.get("audio_duration_s")
                record["rtf"] = payload.get("rtf")
                record["created_at"] = payload.get("created_at")
                record["finished_at"] = payload.get("finished_at")
                record["error_code"] = payload.get("error_code")
                record["error_reason"] = payload.get("error_message")
                record["client_wall_s"] = round(time.perf_counter() - started, 4)
                return record
        if time.perf_counter() >= deadline:
            record["error_code"] = "client_timeout"
            record["error_reason"] = f"job did not finish within {cfg.job_timeout_s:.0f} s"
            record["client_wall_s"] = round(time.perf_counter() - started, 4)
            return record
        await asyncio.sleep(0.1)


async def run_workload(
    client: httpx.AsyncClient,
    cfg: RunConfig,
    jobs: list[dict[str, Any]],
    *,
    audio_bytes: bytes,
    audio_name: str,
) -> None:
    for index in range(1, cfg.jobs + 1):
        jobs.append(
            await run_one_job(
                client, cfg, index=index, audio_bytes=audio_bytes, audio_name=audio_name
            )
        )


# --------------------------------------------------------------------------- #
# Synthetic CPU load (gives the CPU contrast something to measure under --fake)
# --------------------------------------------------------------------------- #


class CpuSpinner:
    """A bounded busy-loop child process, visible to both CPU samplers."""

    def __init__(self, seconds: float) -> None:
        self.seconds = max(0.0, seconds)
        self._proc: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        if self.seconds <= 0:
            return
        code = (
            "import time\n"
            f"end = time.monotonic() + {self.seconds + 5.0:.3f}\n"
            "x = 0\n"
            "while time.monotonic() < end:\n"
            "    x += 1\n"
        )
        try:
            self._proc = subprocess.Popen(
                [sys.executable, "-c", code],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:  # pragma: no cover - spinner is optional
            self._proc = None

    def stop(self) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            proc.wait()


# --------------------------------------------------------------------------- #
# Measurement loop
# --------------------------------------------------------------------------- #


async def measure(
    cfg: RunConfig,
    *,
    base_url: str,
    api_pid: int | None,
    data_dir: Path | None,
    samples: list[dict[str, Any]],
    jobs: list[dict[str, Any]],
    audio_bytes: bytes | None,
    audio_name: str,
    stats_before: dict[str, Any],
    stats_after: dict[str, Any],
    stream: TextIO,
) -> None:
    """Sample both sources while the workload runs, then capture final stats."""
    timeout = httpx.Timeout(30.0, connect=10.0)
    limits = httpx.Limits(max_connections=8)
    sampler = IndependentSampler(api_pid=api_pid, data_dir=data_dir)

    async with httpx.AsyncClient(
        base_url=base_url, timeout=timeout, limits=limits, trust_env=False
    ) as client:
        spinner = CpuSpinner(cfg.spin_seconds) if cfg.should_spin else None
        if spinner is not None:
            spinner.start()
        workload: asyncio.Task[None] | None = None
        if cfg.jobs > 0 and audio_bytes is not None:
            workload = asyncio.create_task(
                run_workload(client, cfg, jobs, audio_bytes=audio_bytes, audio_name=audio_name)
            )
        stop = asyncio.Event()
        collector: asyncio.Task[None] | None = None
        try:
            collector = asyncio.create_task(_collect_samples(client, sampler, cfg, samples, stop))
            started = time.monotonic()
            while time.monotonic() - started < cfg.duration_s:
                await asyncio.sleep(min(0.5, cfg.interval_s))
            if workload is not None:
                try:
                    await asyncio.wait_for(workload, timeout=cfg.max_duration_s)
                except TimeoutError:
                    workload.cancel()
                    print("[warn] workload did not finish before the hard cap", file=stream)
        finally:
            stop.set()
            if collector is not None:
                await asyncio.gather(collector, return_exceptions=True)
            if spinner is not None:
                spinner.stop()

        try:
            response = await client.get("/api/v1/stats")
            response.raise_for_status()
            stats_after.update(response.json())
        except (httpx.HTTPError, ValueError) as exc:
            stats_after["error"] = f"{type(exc).__name__}: {exc}"

        if stats_before.get("audio_seconds") is None and stats_after.get("audio_seconds") is None:
            print("[warn] /api/v1/stats was unavailable; duration check skipped", file=stream)


# --------------------------------------------------------------------------- #
# Artifacts
# --------------------------------------------------------------------------- #


def _utc_iso() -> str:
    return datetime.now(UTC).isoformat()


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


def _loadavg() -> list[float] | None:
    try:
        return list(os.getloadavg())
    except OSError:
        return None


def _read_governor() -> str | None:
    try:
        return (
            Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
            .read_text(encoding="utf-8")
            .strip()
        )
    except OSError:
        return None


def _tool_version(tool: str) -> str | None:
    try:
        completed = subprocess.run(
            [tool, "-version"], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = (completed.stdout or completed.stderr).strip().splitlines()
    return lines[0] if lines else None


def _sha256_or_none(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return sha256_file(Path(path))
    except OSError:
        return None


def default_run_id() -> str:
    return "observability-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _mode(cfg: RunConfig) -> str:
    if cfg.attach:
        return "attach"
    return "disposable_fake" if cfg.fake else "disposable_real"


def _safe_env(server_env: dict[str, str]) -> dict[str, str]:
    if "VOXMANCER_DATA_DIR" in server_env:
        safe = dict(server_env)
        safe["VOXMANCER_DATA_DIR"] = _TEMP_DATA_DIR_MARKER
        return safe
    return dict(server_env)


def build_manifest(
    cfg: RunConfig,
    *,
    created_at: str,
    argv: list[str],
    engine_id: str,
    engine_version: str,
    audio_sha: str | None,
    audio_duration: float | None,
    base_url: str,
    server_env: dict[str, str],
) -> dict[str, Any]:
    fake_note = "FAKE ENGINE: synthetic smoke data; not benchmark evidence. " if cfg.fake else ""
    definitions = metric_definitions(cfg)
    return {
        "experiment_id": cfg.experiment_id,
        "run_id": cfg.run_id,
        "created_at": created_at,
        "hypothesis": cfg.hypothesis,
        "scenario": "observability",
        "mode": _mode(cfg),
        "fake": cfg.fake,
        "base_url": base_url,
        "engine": {"id": engine_id, "version": engine_version},
        "dataset": {
            "audio_name": None if cfg.audio is None else Path(cfg.audio).name,
            "sha256": audio_sha,
            "duration_s": _round(audio_duration, 3),
        },
        "workload": {
            "jobs": cfg.jobs,
            "fake_delay_s": cfg.fake_delay_s,
            "job_timeout_s": cfg.job_timeout_s,
            "cpu_spin": cfg.should_spin,
            "spin_seconds": cfg.spin_seconds if cfg.should_spin else 0.0,
        },
        "sampling": {
            "interval_s": cfg.interval_s,
            "duration_s": cfg.duration_s,
            "alignment_tolerance_s": cfg.alignment_tolerance_s,
        },
        "tolerances": {
            "relative": cfg.relative_tolerance,
            "absolute_bytes": cfg.abs_tol_bytes,
            "absolute_ratio": cfg.abs_tol_ratio,
            "absolute_seconds": cfg.abs_tol_seconds,
            "pass_fraction": cfg.pass_fraction,
        },
        "comparisons": [
            {
                "key": definition.key,
                "kind": definition.kind,
                "unit": definition.unit,
                "description": definition.description,
                "limitation": definition.limitation,
                "tolerance": {"relative": definition.rel_tol, "absolute": definition.abs_tol},
                "voxmancer_path": definition.vox_path,
                "independent_path": definition.indep_path,
            }
            for definition in definitions
        ],
        "controls": {
            "no_other_jobs": True,
            "sampler_is_independent": True,
            "governor_recorded": _read_governor() is not None,
            "rusage_self_is_crosscheck_only": True,
        },
        "server_env": _safe_env(server_env),
        "outputs": {
            "samples": "results/samples.jsonl",
            "jobs": "results/jobs.jsonl",
            "summary": "summary.json",
            "fingerprint": "fingerprint.json",
        },
        "command": argv,
        "notes": fake_note + cfg.notes,
    }


def build_fingerprint(
    cfg: RunConfig,
    *,
    created_at: str,
    argv: list[str],
    engine_id: str,
    engine_version: str,
    audio_sha: str | None,
    audio_duration: float | None,
    disk_utilization: float | None,
) -> dict[str, Any]:
    return {
        "experiment_id": cfg.experiment_id,
        "run_id": cfg.run_id,
        "created_at": created_at,
        "fake": cfg.fake,
        "mode": _mode(cfg),
        "host": {
            "cpu": cpu_model(),
            "ram_gib": mem_total_gib(),
            "kernel": platform.release(),
            "os": platform.platform(),
            "python": platform.python_version(),
        },
        "loadavg_start": _loadavg(),
        "engine": {
            "id": engine_id,
            "version": engine_version,
            "binary_sha256": _sha256_or_none(cfg.binary if not cfg.fake else None),
            "threads": cfg.threads,
        },
        "model": {
            "label": cfg.model_label,
            "path_name": Path(cfg.model).name if cfg.model is not None else None,
            "sha256": _sha256_or_none(cfg.model if not cfg.fake else None),
            "quant": cfg.quant,
        },
        "dataset": {
            "audio_name": None if cfg.audio is None else Path(cfg.audio).name,
            "sha256": audio_sha,
            "duration_s": _round(audio_duration, 3),
        },
        "runtime": {
            "python": platform.python_version(),
            "ffmpeg": _tool_version("ffmpeg"),
            "ffprobe": _tool_version("ffprobe"),
            "omp_threads": os.environ.get("OMP_NUM_THREADS"),
        },
        "disk_utilization": _round(disk_utilization),
        "governor": _read_governor(),
        "gpu": gpu_fingerprint(),
        "command": argv,
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as sink:
        for record in records:
            sink.write(json.dumps(record, ensure_ascii=False) + "\n")


def _series(samples: list[dict[str, Any]], getter: Any) -> list[float]:
    values: list[float] = []
    for sample in samples:
        number = as_number(getter(sample))
        if number is not None:
            values.append(number)
    return values


def build_diagnostics(
    samples: list[dict[str, Any]],
    *,
    stats_before: dict[str, Any],
    stats_after: dict[str, Any],
    jobs: list[dict[str, Any]],
) -> dict[str, Any]:
    process_cpu = _series(samples, lambda s: s["independent"]["api"]["process_cpu_cores_window"])
    tree_pss = _series(samples, lambda s: s["independent"]["tree"]["pss_bytes"])
    tree_processes = _series(samples, lambda s: s["independent"]["tree"]["processes"])
    api_hwm = _series(samples, lambda s: s["independent"]["api"]["hwm_bytes"])
    in_flight: list[float] = []
    for sample in samples:
        payload = sample.get("voxmancer_metrics")
        if payload is None:
            continue
        value = as_number(payload.get("inference_in_flight"))
        if value is not None:
            in_flight.append(value)

    job_duration_delta = None
    if (
        stats_before.get("job_duration_seconds_sum") is not None
        and stats_after.get("job_duration_seconds_sum") is not None
    ):
        job_duration_delta = (
            stats_after["job_duration_seconds_sum"] - stats_before["job_duration_seconds_sum"]
        )

    client_wall = [
        float(record["client_wall_s"]) for record in jobs if record.get("client_wall_s") is not None
    ]
    return {
        "api_process_cpu_cores": summary_stats(process_cpu),
        "tree_pss_bytes": summary_stats(tree_pss),
        "tree_processes": summary_stats(tree_processes),
        "api_peak_rss_bytes": max(api_hwm) if api_hwm else None,
        "inference_in_flight_max": max(in_flight) if in_flight else None,
        "job_duration_seconds_sum_delta": _round(job_duration_delta),
        "client_wall_seconds_sum": _round(sum(client_wall), 4) if client_wall else None,
        "note": (
            "diagnostics are not pass/fail: Voxmancer reports host CPU, not process CPU; "
            "client wall time includes queue and polling overhead"
        ),
    }


def build_self_check(
    rusage_before: Any, jiffies_before: int | None, clk_tck: int
) -> dict[str, Any]:
    """Cross-check the observer's own /proc jiffy maths against getrusage(RUSAGE_SELF)."""
    rusage_after = resource.getrusage(resource.RUSAGE_SELF)
    rusage_cpu = (rusage_after.ru_utime - rusage_before.ru_utime) + (
        rusage_after.ru_stime - rusage_before.ru_stime
    )
    jiffies_after = _self_jiffies()
    proc_cpu = None
    if jiffies_before is not None and jiffies_after is not None and clk_tck > 0:
        proc_cpu = (jiffies_after - jiffies_before) / clk_tck
    difference = None if proc_cpu is None else abs(proc_cpu - rusage_cpu)
    return {
        "method": (
            "observer process CPU from /proc/self/stat jiffies vs "
            "resource.getrusage(RUSAGE_SELF); RUSAGE_SELF is a cross-check only and is "
            "never used to measure the server"
        ),
        "rusage_cpu_s": _round(rusage_cpu),
        "proc_cpu_s": _round(proc_cpu),
        "abs_difference_s": _round(difference),
        "agree": None if difference is None else difference <= 0.25,
    }


def _self_jiffies() -> int | None:
    text = _read_text(Path("/proc/self/stat"))
    if text is None:
        return None
    stat = parse_proc_stat(text)
    return None if stat is None else stat.jiffies


def build_summary(
    cfg: RunConfig,
    *,
    samples: list[dict[str, Any]],
    jobs: list[dict[str, Any]],
    stats_before: dict[str, Any],
    stats_after: dict[str, Any],
    probed_duration_s: float | None,
    self_check: dict[str, Any],
    api_pid: int | None,
) -> dict[str, Any]:
    definitions = metric_definitions(cfg)
    metrics = analyze_samples(samples, definitions=definitions, pass_fraction=cfg.pass_fraction)

    completed = [job for job in jobs if job.get("status") == "completed"]
    duration = analyze_duration(
        before_audio_seconds=as_number(stats_before.get("audio_seconds")),
        after_audio_seconds=as_number(stats_after.get("audio_seconds")),
        completed_jobs=len(completed),
        probed_duration_s=probed_duration_s,
        cfg=cfg,
    )
    metrics["duration.audio_seconds_total"] = duration
    overall = overall_verdict(metrics)
    overall["duration"] = duration["verdict"]

    aligned = [sample for sample in samples if sample.get("aligned")]

    return {
        "experiment_id": cfg.experiment_id,
        "run_id": cfg.run_id,
        "generated_at": _utc_iso(),
        "fake": cfg.fake,
        "mode": _mode(cfg),
        "method": {
            "sampling_interval_s": cfg.interval_s,
            "alignment_tolerance_s": cfg.alignment_tolerance_s,
            "samples": len(samples),
            "aligned_samples": len(aligned),
            "rusage_self": "cross-check only, never the sole source",
        },
        "tolerances": {
            "relative": cfg.relative_tolerance,
            "absolute_bytes": cfg.abs_tol_bytes,
            "absolute_ratio": cfg.abs_tol_ratio,
            "absolute_seconds": cfg.abs_tol_seconds,
            "pass_fraction": cfg.pass_fraction,
        },
        "metrics": metrics,
        "overall": overall,
        "diagnostics": build_diagnostics(
            samples, stats_before=stats_before, stats_after=stats_after, jobs=jobs
        ),
        "self_check": self_check,
        "workload": {
            "jobs_submitted": len(jobs),
            "jobs_completed": len(completed),
            "jobs_failed": [job for job in jobs if job.get("status") != "completed"],
        },
        "api_pid": api_pid,
        "notes": ("FAKE ENGINE: synthetic smoke data; not benchmark evidence. " if cfg.fake else "")
        + cfg.notes,
    }


# --------------------------------------------------------------------------- #
# Runner
# --------------------------------------------------------------------------- #


def _validate(cfg: RunConfig) -> None:
    if cfg.port > 65535:
        raise SetupError("--port must be <= 65535", code="invalid_port")
    if "/" in cfg.run_id or "\\" in cfg.run_id or cfg.run_id in {".", ".."}:
        raise SetupError("--run-id must be a single directory name", code="invalid_run_id")
    if cfg.attach:
        return
    if not cfg.fake:
        if cfg.binary is None or not Path(cfg.binary).is_file():
            raise SetupError("--binary is required and must exist", code="binary_missing")
        if cfg.model is None or not Path(cfg.model).is_file():
            raise SetupError("--model is required and must exist", code="model_missing")
    if cfg.jobs > 0:
        if cfg.audio is None:
            raise SetupError("--audio is required when --jobs > 0", code="audio_missing")
        if not Path(cfg.audio).is_file():
            raise SetupError(f"audio file not found: {cfg.audio}", code="audio_missing")


def run_harness(
    cfg: RunConfig, *, argv: list[str] | None = None, stream: TextIO | None = None
) -> int:
    out = stream or sys.stdout
    command = argv or list(sys.argv)
    _validate(cfg)

    run_dir = Path(cfg.out) / cfg.run_id
    if run_dir.exists() and any(run_dir.iterdir()) and not cfg.force:
        raise SetupError(
            f"run directory is not empty: {run_dir} (use --force to overwrite)",
            code="run_dir_not_empty",
        )
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "results").mkdir(parents=True, exist_ok=True)

    audio_sha: str | None = None
    audio_duration: float | None = None
    audio_bytes: bytes | None = None
    audio_name = ""
    if cfg.audio is not None and cfg.jobs > 0:
        try:
            info = probe(cfg.audio)
        except Exception as exc:  # noqa: BLE001 - ffprobe failures are setup errors
            raise SetupError(
                f"cannot probe audio {cfg.audio}: {type(exc).__name__}: {exc}",
                code="audio_invalid",
            ) from exc
        audio_duration = info.duration_s
        audio_sha = sha256_file(cfg.audio)
        audio_bytes = cfg.audio.read_bytes()
        audio_name = Path(cfg.audio).name

    engine_id, engine_version = _probe_engine(cfg)
    created_at = _utc_iso()

    data_dir: Path | None = None
    handle: ServerHandle | None = None
    server_env: dict[str, str] = {}
    base_url: str
    api_pid: int | None = cfg.server_pid if cfg.attach else None

    if cfg.attach:
        base_url = cfg.base_url or ""
    else:
        tmp_parent = Path(os.environ.get("VOXMANCER_BENCH_TMP", "/tmp"))
        data_dir = Path(tempfile.mkdtemp(prefix="voxmancer-m4-observability-", dir=str(tmp_parent)))
        server_env = build_server_env(
            data_dir=data_dir,
            host="127.0.0.1",
            port=cfg.port,
            level_max=max(1, cfg.jobs),
            fake=cfg.fake,
            fake_delay_s=cfg.fake_delay_s,
            binary=cfg.binary,
            model=cfg.model,
            threads=cfg.threads,
        )
        base_url = f"http://127.0.0.1:{cfg.port}"

    disk_util = None
    if data_dir is not None:
        try:
            usage = shutil.disk_usage(data_dir)
            disk_util = usage.used / usage.total if usage.total else None
        except OSError:
            disk_util = None

    _write_json(
        run_dir / "manifest.json",
        build_manifest(
            cfg,
            created_at=created_at,
            argv=command,
            engine_id=engine_id,
            engine_version=engine_version,
            audio_sha=audio_sha,
            audio_duration=audio_duration,
            base_url=base_url,
            server_env=server_env,
        ),
    )
    _write_json(
        run_dir / "fingerprint.json",
        build_fingerprint(
            cfg,
            created_at=created_at,
            argv=command,
            engine_id=engine_id,
            engine_version=engine_version,
            audio_sha=audio_sha,
            audio_duration=audio_duration,
            disk_utilization=disk_util,
        ),
    )

    samples: list[dict[str, Any]] = []
    jobs: list[dict[str, Any]] = []
    stats_before: dict[str, Any] = {}
    stats_after: dict[str, Any] = {}
    headers = {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else None
    clk_tck = default_clk_tck()
    rusage_before = resource.getrusage(resource.RUSAGE_SELF)
    jiffies_before = _self_jiffies()

    try:
        if not cfg.attach:
            assert data_dir is not None
            handle = start_server(cfg, data_dir, server_env)  # type: ignore[arg-type]
            if not wait_healthy(handle, cfg.port, cfg.startup_timeout_s):
                raise SetupError(
                    "the server did not become healthy; log tail:\n" + handle.log_tail(),
                    code="server_unhealthy",
                )
            api_pid = handle.proc.pid

        with httpx.Client(timeout=10.0, trust_env=False, headers=headers) as preflight:
            try:
                response = preflight.get(f"{base_url}/api/v1/stats")
                response.raise_for_status()
                stats_before.update(response.json())
            except (httpx.HTTPError, ValueError) as exc:
                print(f"[warn] /api/v1/stats before workload: {exc}", file=out)

        asyncio.run(
            measure(
                cfg,
                base_url=base_url,
                api_pid=api_pid,
                data_dir=data_dir,
                samples=samples,
                jobs=jobs,
                audio_bytes=audio_bytes,
                audio_name=audio_name,
                stats_before=stats_before,
                stats_after=stats_after,
                stream=out,
            )
        )
    finally:
        if handle is not None:
            handle.stop(cfg.shutdown_timeout_s)
        if data_dir is not None:
            shutil.rmtree(data_dir, ignore_errors=True)

    self_check = build_self_check(rusage_before, jiffies_before, clk_tck)
    summary = build_summary(
        cfg,
        samples=samples,
        jobs=jobs,
        stats_before=stats_before,
        stats_after=stats_after,
        probed_duration_s=audio_duration,
        self_check=self_check,
        api_pid=api_pid,
    )
    _write_jsonl(run_dir / "results" / "samples.jsonl", samples)
    _write_jsonl(run_dir / "results" / "jobs.jsonl", jobs)
    _write_json(run_dir / "summary.json", summary)

    fingerprint_path = run_dir / "fingerprint.json"
    try:
        fingerprint = json.loads(fingerprint_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        fingerprint = {}
    if isinstance(fingerprint, dict):
        fingerprint["loadavg_end"] = _loadavg()
        fingerprint["api_pid"] = api_pid
        _write_json(fingerprint_path, fingerprint)

    overall = summary["overall"]
    print(
        f"done: {overall['verdict']} ({overall['passed']}/{overall['measured']} tolerance "
        f"metrics passed, {len(overall['unavailable'])} unavailable) -> {run_dir}",
        file=out,
    )
    if cfg.fake:
        print("note: FAKE engine run; smoke data only, not benchmark evidence", file=out)
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def _positive_int(raw: str) -> int:
    value = int(raw)
    if value < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return value


def _non_negative_int(raw: str) -> int:
    value = int(raw)
    if value < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return value


def _positive_float(raw: str) -> float:
    value = float(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return value


def _non_negative_float(raw: str) -> float:
    value = float(raw)
    if value < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return value


def _fraction(raw: str) -> float:
    value = float(raw)
    if not 0.0 <= value <= 1.0:
        raise argparse.ArgumentTypeError("must be between 0 and 1")
    return value


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Independent CPU/RSS/memory/disk observability contrast (M4-E01)"
    )
    parser.add_argument("--binary", type=Path, default=None, help="path to the crispasr binary")
    parser.add_argument("--model", type=Path, default=None, help="path to the GGUF model")
    parser.add_argument("--model-label", default="nano")
    parser.add_argument("--quant", default="q4_k")
    parser.add_argument("--threads", type=_positive_int, default=4)
    parser.add_argument("--language", default="es")
    parser.add_argument("--fake", action="store_true", help="run the deterministic fake engine")
    parser.add_argument("--fake-delay-s", type=_non_negative_float, default=0.0)

    parser.add_argument("--audio", type=Path, default=None)
    parser.add_argument("--jobs", type=_non_negative_int, default=3)
    parser.add_argument("--job-timeout-s", type=_positive_float, default=300.0)
    parser.add_argument("--cpu-spin", action="store_true", help="add a bounded synthetic CPU load")
    parser.add_argument("--spin-s", type=_non_negative_float, default=0.0)

    parser.add_argument("--base-url", default=None, help="attach to a running server")
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--server-pid", type=_positive_int, default=None)

    parser.add_argument("--experiment-id", default="M4-E01")
    parser.add_argument("--hypothesis", default="H1")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_ROOT / "M4-E01")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--port", type=_positive_int, default=8098)
    parser.add_argument("--interval-s", type=_positive_float, default=1.0)
    parser.add_argument("--duration-s", type=_positive_float, default=30.0)
    parser.add_argument("--max-duration-s", type=_positive_float, default=900.0)
    parser.add_argument(
        "--alignment-tolerance-s", type=_positive_float, default=DEFAULT_ALIGNMENT_TOLERANCE_S
    )
    parser.add_argument("--rel-tol", type=lambda raw: _fraction(raw), default=0.05)
    parser.add_argument(
        "--abs-tol-bytes", type=_positive_float, default=float(DEFAULT_ABS_TOL_BYTES)
    )
    parser.add_argument("--abs-tol-ratio", type=_positive_float, default=DEFAULT_ABS_TOL_RATIO)
    parser.add_argument("--abs-tol-seconds", type=_positive_float, default=DEFAULT_ABS_TOL_SECONDS)
    parser.add_argument("--pass-fraction", type=_fraction, default=DEFAULT_PASS_FRACTION)
    parser.add_argument("--startup-timeout-s", type=_positive_float, default=60.0)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--notes", default="")
    return parser.parse_args(argv)


def _config_from_args(args: argparse.Namespace) -> RunConfig:
    run_id = args.run_id or default_run_id()
    return RunConfig(
        fake=args.fake,
        binary=args.binary,
        model=args.model,
        model_label=args.model_label,
        quant=args.quant,
        threads=args.threads,
        language=args.language,
        audio=args.audio,
        jobs=args.jobs,
        job_timeout_s=args.job_timeout_s,
        fake_delay_s=args.fake_delay_s,
        cpu_spin=args.cpu_spin,
        spin_s=args.spin_s,
        base_url=args.base_url,
        api_key=args.api_key,
        server_pid=args.server_pid,
        experiment_id=args.experiment_id,
        hypothesis=args.hypothesis,
        out=args.out,
        run_id=run_id,
        port=args.port,
        interval_s=args.interval_s,
        duration_s=args.duration_s,
        max_duration_s=args.max_duration_s,
        alignment_tolerance_s=args.alignment_tolerance_s,
        relative_tolerance=args.rel_tol,
        abs_tol_bytes=args.abs_tol_bytes,
        abs_tol_ratio=args.abs_tol_ratio,
        abs_tol_seconds=args.abs_tol_seconds,
        pass_fraction=args.pass_fraction,
        startup_timeout_s=args.startup_timeout_s,
        force=args.force,
        notes=args.notes,
    )


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv[1:] if argv is None else argv
    args = _parse_args(raw)

    def _handle_signal(signum: int, frame: Any) -> None:  # noqa: ARG001
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGTERM, _handle_signal)
    except (ValueError, OSError):
        pass

    try:
        cfg = _config_from_args(args)
        return run_harness(cfg, argv=[sys.executable, str(Path(__file__).resolve()), *raw])
    except SetupError as exc:
        print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
