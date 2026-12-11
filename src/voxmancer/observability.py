"""System observability sampling for M4.1.

The module reads Linux ``/proc`` and ``/sys`` trees with plain stdlib calls and
never invents a value: every source that cannot be read is reported as
unavailable with a reason. The ``SystemSampler`` takes the roots, the data
directory and the clock as constructor arguments so it can be exercised against
temporary fake trees in tests.

It deliberately does not import ``prometheus_client``; exposing the snapshot as
metrics lives in ``voxmancer.metrics``.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from voxmancer.gpu import (
    GpuMetricsProvider,
    GpuSnapshot,
    GpuUnavailable,
    detect_gpu_provider,
)

AVAILABILITY_KEYS: tuple[str, ...] = (
    "cpu",
    "memory",
    "disk",
    "temperature",
    "energy",
    "inference_rss",
    "pipeline_rss",
    "ffmpeg_rss",
    "gpu",
)

DATA_DIR_KINDS: tuple[str, ...] = ("audio", "artifacts", "work", "database", "wal", "total")

_MAX_TEMPERATURE_SENSORS = 8
_MAX_ENERGY_COUNTERS = 8
_MAX_SENSOR_LABEL = 48


@dataclass(frozen=True, slots=True)
class DataDirBytes:
    """Bytes under the data directory, split into stable low-cardinality kinds."""

    audio: int
    artifacts: int
    work: int
    database: int
    wal: int
    total: int


@dataclass(frozen=True, slots=True)
class TemperatureReading:
    sensor: str
    celsius: float


@dataclass(frozen=True, slots=True)
class SystemSnapshot:
    """A point-in-time view of the host. ``None`` means "could not be read"."""

    cpu_utilization: float | None = None
    process_rss_bytes: int | None = None
    inference_rss_bytes: int | None = None
    pipeline_rss_bytes: int | None = None
    ffmpeg_rss_bytes: int | None = None
    memory_total_bytes: int | None = None
    memory_available_bytes: int | None = None
    disk_utilization: float | None = None
    data_dir_bytes: DataDirBytes | None = None
    temperatures: tuple[TemperatureReading, ...] = ()
    energy_joules: float | None = None
    gpu: GpuSnapshot | GpuUnavailable | None = None
    availability: dict[str, bool] = field(default_factory=dict)
    unavailable_reasons: dict[str, str] = field(default_factory=dict)

    def is_available(self, metric: str) -> bool:
        return bool(self.availability.get(metric, False))


def unavailable_snapshot(reason: str = "unavailable") -> SystemSnapshot:
    """An all-unavailable snapshot, used when sampling itself fails."""
    return SystemSnapshot(
        availability={key: False for key in AVAILABILITY_KEYS},
        unavailable_reasons={key: reason for key in AVAILABILITY_KEYS},
    )


# -- pure parsers -----------------------------------------------------


def parse_cpu_stat(text: str) -> tuple[float, float] | None:
    """Return ``(total_ticks, idle_ticks)`` for the aggregate ``cpu`` line.

    ``idle`` includes ``iowait``; guest time is already part of user/nice and is
    excluded so it is not counted twice. Returns ``None`` when the line is
    missing or malformed.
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
    """CPU utilization over the interval between two ``/proc/stat`` samples."""
    if previous is None or current is None:
        return None
    total_delta = current[0] - previous[0]
    idle_delta = current[1] - previous[1]
    if total_delta <= 0:
        return None
    idle_ratio = min(1.0, max(0.0, idle_delta / total_delta))
    return 1.0 - idle_ratio


def parse_meminfo(text: str) -> dict[str, int]:
    """Parse ``/proc/meminfo`` into ``{name: bytes}`` (values are in kB)."""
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


def parse_status_rss(text: str) -> int | None:
    """Return ``VmRSS`` from a ``/proc/<pid>/status`` body in bytes."""
    for line in text.splitlines():
        key, sep, rest = line.partition(":")
        if not sep or key.strip() != "VmRSS":
            continue
        parts = rest.split()
        if not parts:
            return None
        try:
            value = int(parts[0])
        except ValueError:
            return None
        return value * 1024
    return None


def sum_status_rss(proc_root: Path, pids: Iterable[int]) -> int | None:
    """Sum ``VmRSS`` for the given PIDs; ``None`` if none could be read.

    Missing or unreadable ``/proc`` entries (a process that already exited, or a
    recycled PID) are skipped silently: observability must never break a scrape.
    """
    total = 0
    found = False
    for pid in pids:
        if pid <= 0:
            continue
        try:
            text = (proc_root / str(pid) / "status").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rss = parse_status_rss(text)
        if rss is None:
            continue
        total += rss
        found = True
    return total if found else None


def _read_stat_ppid(text: str) -> int | None:
    """Parent PID from a ``/proc/<pid>/stat`` body (comm may contain spaces)."""
    close = text.rfind(")")
    if close < 0:
        return None
    fields = text[close + 2 :].split()
    if len(fields) < 2:
        return None
    try:
        return int(fields[1])
    except ValueError:
        return None


def descendant_pids(proc_root: Path, root_pid: int) -> list[int]:
    """All transitive children of ``root_pid`` from the given ``/proc`` tree."""
    if root_pid <= 0:
        return []
    parents: dict[int, int] = {}
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            text = (entry / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        ppid = _read_stat_ppid(text)
        if ppid is not None:
            parents[int(entry.name)] = ppid
    children: dict[int, list[int]] = {}
    for pid, ppid in parents.items():
        children.setdefault(ppid, []).append(pid)
    found: list[int] = []
    seen = {root_pid}
    frontier = [root_pid]
    while frontier:
        current = frontier.pop()
        for child in children.get(current, []):
            if child not in seen:
                seen.add(child)
                found.append(child)
                frontier.append(child)
    return sorted(found)


def process_comm(proc_root: Path, pid: int) -> str:
    """Process name from ``comm``; empty when it cannot be read."""
    try:
        return (
            (proc_root / str(pid) / "comm")
            .read_text(encoding="utf-8", errors="replace")
            .strip()
            .lower()
        )
    except OSError:
        return ""


def measure_data_dir(data_dir: Path) -> DataDirBytes:
    """Walk ``data_dir`` once and split its bytes into stable categories."""
    sizes = {"audio": 0, "artifacts": 0, "work": 0, "database": 0, "wal": 0}
    total = 0
    if data_dir.is_dir():
        for root, _dirs, files in os.walk(data_dir, onerror=_ignore_oserror):
            root_path = Path(root)
            for name in files:
                candidate = root_path / name
                try:
                    size = candidate.stat().st_size
                except OSError:
                    continue
                total += size
                try:
                    relative = candidate.relative_to(data_dir)
                except ValueError:
                    continue
                parts = relative.parts
                if len(parts) > 1 and parts[0] in {"audio", "artifacts", "work"}:
                    sizes[parts[0]] += size
                elif len(parts) == 1 and relative.name == "voxmancer.db":
                    sizes["database"] += size
                elif relative.name == "voxmancer.db-wal":
                    sizes["wal"] += size
    return DataDirBytes(total=total, **sizes)


def read_temperatures(
    sys_root: Path, limit: int = _MAX_TEMPERATURE_SENSORS
) -> tuple[TemperatureReading, ...]:
    """Read ``hwmon`` temperature inputs; the label is ``name:tempN``."""
    base = sys_root / "class" / "hwmon"
    if not base.is_dir():
        return ()
    readings: list[TemperatureReading] = []
    for hwmon in sorted(base.glob("hwmon*")):
        sensor_name = hwmon.name
        try:
            candidate = (hwmon / "name").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            candidate = ""
        if candidate:
            sensor_name = candidate
        for temp_input in sorted(hwmon.glob("temp*_input")):
            try:
                raw = int(temp_input.read_text(encoding="utf-8", errors="replace").strip())
            except (OSError, ValueError):
                continue
            sensor_id = temp_input.name.removesuffix("_input")
            label = f"{sensor_name}:{sensor_id}"[:_MAX_SENSOR_LABEL]
            readings.append(TemperatureReading(sensor=label, celsius=raw / 1000.0))
            if len(readings) >= limit:
                return tuple(readings)
    return tuple(readings)


def read_energy_joules(sys_root: Path, limit: int = _MAX_ENERGY_COUNTERS) -> float | None:
    """Sum RAPL/powercap ``energy_uj`` counters, converting microjoules to joules."""
    base = sys_root / "class" / "powercap"
    if not base.is_dir():
        return None
    total = 0.0
    found = 0
    for energy_file in sorted(base.rglob("energy_uj")):
        # RAPL exposes package domains as ``intel-rapl:0`` and subdomains as
        # ``intel-rapl:0:0``. Summing both double counts the same energy.
        if energy_file.parent.name.count(":") != 1:
            continue
        try:
            microjoules = int(energy_file.read_text(encoding="utf-8", errors="replace").strip())
        except (OSError, ValueError):
            continue
        total += microjoules / 1_000_000.0
        found += 1
        if found >= limit:
            break
    return total if found else None


class _DataDirCache:
    """Small TTL cache so repeated scrapes do not walk the tree every time."""

    def __init__(self, data_dir: Path, ttl_s: float, clock: Callable[[], float]) -> None:
        self._data_dir = data_dir
        self._ttl_s = ttl_s
        self._clock = clock
        self._value: DataDirBytes | None = None
        self._stamp: float | None = None

    def get(self, *, force: bool = False) -> DataDirBytes:
        now = self._clock()
        if (
            not force
            and self._ttl_s > 0
            and self._value is not None
            and self._stamp is not None
            and now - self._stamp < self._ttl_s
        ):
            return self._value
        self._value = measure_data_dir(self._data_dir)
        self._stamp = now
        return self._value


class SystemSampler:
    """Reads host metrics from ``/proc`` and ``/sys`` with no runtime dependency."""

    def __init__(
        self,
        *,
        data_dir: Path | str,
        proc_root: Path | str = Path("/proc"),
        sys_root: Path | str = Path("/sys"),
        dev_root: Path | str = Path("/dev"),
        gpu_provider: GpuMetricsProvider | None = None,
        clock: Callable[[], float] = time.monotonic,
        cache_ttl_s: float = 10.0,
    ) -> None:
        self._data_dir = Path(data_dir)
        self._proc_root = Path(proc_root)
        self._sys_root = Path(sys_root)
        self._dev_root = Path(dev_root)
        self._clock = clock
        self._data_cache = _DataDirCache(self._data_dir, cache_ttl_s, clock)
        self._last_cpu: tuple[float, float] | None = None
        self._lock = threading.Lock()
        self._gpu_provider = gpu_provider or detect_gpu_provider(
            sys_root=self._sys_root, dev_root=self._dev_root
        )

    # -- public -------------------------------------------------------

    def data_dir_bytes(self, *, force: bool = False) -> DataDirBytes:
        with self._lock:
            return self._data_cache.get(force=force)

    def sample(self) -> SystemSnapshot:
        with self._lock:
            cpu = self._sample_cpu()
            memory_total, memory_available = self._sample_memory()
            process_rss = self._sample_process_rss()
            inference_rss = self._sample_inference_rss()
            pipeline_rss, ffmpeg_rss = self._sample_pipeline_rss(inference_rss)
            disk_utilization, data_dir_bytes = self._sample_disk()
            temperatures = read_temperatures(self._sys_root)
            energy = read_energy_joules(self._sys_root)
            gpu = self._sample_gpu()

        available: dict[str, bool] = {}
        reasons: dict[str, str] = {}

        def mark(key: str, ok: bool, reason: str) -> None:
            available[key] = ok
            if not ok:
                reasons[key] = reason

        mark(
            "cpu",
            cpu is not None,
            "first_sample" if cpu is None else "",
        )
        mark(
            "memory",
            memory_total is not None and memory_available is not None,
            "proc_meminfo_unavailable",
        )
        mark(
            "disk",
            disk_utilization is not None and data_dir_bytes is not None,
            "data_dir_unavailable",
        )
        mark("temperature", bool(temperatures), "no_readable_sensors")
        mark("energy", energy is not None, "no_rapl_counter")
        mark("inference_rss", inference_rss is not None, "no_active_inference_process")
        mark(
            "pipeline_rss",
            pipeline_rss is not None,
            "no_child_processes",
        )
        mark("ffmpeg_rss", ffmpeg_rss is not None, "no_active_ffmpeg_process")
        gpu_ok = isinstance(gpu, GpuSnapshot)
        gpu_reason = (
            "gpu_provider_error"
            if gpu is None
            else (gpu.reason if isinstance(gpu, GpuUnavailable) else "")
        )
        mark("gpu", gpu_ok, gpu_reason or "gpu_metrics_unavailable")

        return SystemSnapshot(
            cpu_utilization=cpu,
            process_rss_bytes=process_rss,
            inference_rss_bytes=inference_rss,
            pipeline_rss_bytes=pipeline_rss,
            ffmpeg_rss_bytes=ffmpeg_rss,
            memory_total_bytes=memory_total,
            memory_available_bytes=memory_available,
            disk_utilization=disk_utilization,
            data_dir_bytes=data_dir_bytes,
            temperatures=temperatures,
            energy_joules=energy,
            gpu=gpu,
            availability=available,
            unavailable_reasons=reasons,
        )

    # -- sources ------------------------------------------------------

    def _read_text(self, path: Path) -> str | None:
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    def _sample_cpu(self) -> float | None:
        text = self._read_text(self._proc_root / "stat")
        current = parse_cpu_stat(text) if text is not None else None
        previous = self._last_cpu
        self._last_cpu = current
        return cpu_utilization(previous, current)

    def _sample_memory(self) -> tuple[int | None, int | None]:
        text = self._read_text(self._proc_root / "meminfo")
        if text is None:
            return None, None
        values = parse_meminfo(text)
        return values.get("MemTotal"), values.get("MemAvailable")

    def _sample_process_rss(self) -> int | None:
        text = self._read_text(self._proc_root / "self" / "status")
        return parse_status_rss(text) if text is not None else None

    def _sample_inference_rss(self) -> int | None:
        from voxmancer.proc import active_pids

        pids = active_pids()
        if not pids:
            return None
        return sum_status_rss(self._proc_root, pids)

    def _sample_pipeline_rss(self, inference_rss: int | None) -> tuple[int | None, int | None]:
        """RSS for all children and for ffmpeg/ffprobe separately (M4-R07).

        ``inference_rss_bytes`` deliberately counts only registered engine
        children. The pipeline aggregate includes short-lived helpers, which is
        why the independent contrast used to fail: it compared the engine-only
        claim against a tree that also held ffmpeg. Both numbers are now
        reported instead of conflating them.
        """
        pids = descendant_pids(self._proc_root, os.getpid())
        if not pids:
            return inference_rss, None
        pipeline = sum_status_rss(self._proc_root, pids)
        ffmpeg_pids = [
            pid for pid in pids if process_comm(self._proc_root, pid) in {"ffmpeg", "ffprobe"}
        ]
        ffmpeg = sum_status_rss(self._proc_root, ffmpeg_pids) if ffmpeg_pids else None
        return pipeline, ffmpeg

    def _sample_gpu(self) -> GpuSnapshot | GpuUnavailable:
        try:
            return self._gpu_provider.snapshot()
        except Exception as exc:  # pragma: no cover - provider must not break a scrape
            return GpuUnavailable(
                vendor=getattr(self._gpu_provider, "vendor", "none"),
                reason="provider_error",
                detail=str(exc)[:200],
            )

    def _sample_disk(self) -> tuple[float | None, DataDirBytes]:
        try:
            usage = shutil.disk_usage(self._data_dir)
        except OSError:
            utilization = None
        else:
            utilization = usage.used / usage.total if usage.total else None
        try:
            data_bytes = self._data_cache.get()
        except OSError:
            return utilization, DataDirBytes(0, 0, 0, 0, 0, 0)
        return utilization, data_bytes


def _ignore_oserror(_error: OSError) -> None:
    return
